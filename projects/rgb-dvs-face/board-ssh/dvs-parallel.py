"""Two frame-preparation CPU processes, fixed shared slots and ordered commit.

Only a four-frame lookahead is allowed. Pixels never cross pickle/pipe queues.
The ordered owner keeps temporal tracking state and consumes each raw bin once.
"""
import multiprocessing

class PreparedDvsRing:
    HEADER=64
    STAMP=struct.Struct('<QQQ')  # absolute sequence + 1, overwrite generation, reset generation
    SLOT=STAMP.size+120*160*8
    SIZE=HEADER+DvsBinRing.CAPACITY*SLOT
    def __init__(self,path,create=False):
        self.fd=os.open(path,os.O_RDWR|(os.O_CREAT|os.O_EXCL if create else 0),0o600)
        if create:os.ftruncate(self.fd,self.SIZE)
        if os.fstat(self.fd).st_size!=self.SIZE:raise ValueError('Prepared DVS ring size')
        self.memory=mmap.mmap(self.fd,self.SIZE)
    def close(self):self.memory.close();os.close(self.fd)


def run_dvs_preparer(input_path,output_path,stop_path,kernel_path,lane,workers,delay_first):
    if (Path(input_path).parent/'onboard').exists():
        os.sched_setaffinity(0,{2+lane})
    raw=DvsBinRing(input_path);ready=PreparedDvsRing(output_path)
    kernel=FastDvsKernels(kernel_path);next_sequence=lane;generation=None;produced=0
    try:
        while not Path(stop_path).exists():
            packet=None
            fcntl.flock(raw.fd,fcntl.LOCK_SH)
            try:
                write,read,dropped,resets=raw.HEADER.unpack_from(raw.memory)
                if generation!=(dropped,resets) or next_sequence<read:
                    next_sequence=read+(lane-read)%workers;generation=(dropped,resets)
                if next_sequence<min(write,read+4):
                    offset=64+(next_sequence%raw.CAPACITY)*raw.SLOT_BYTES+raw.STAMP.size+raw.STATE_BYTES
                    packet=np.frombuffer(raw.memory,'<u4',2*120*160,offset).reshape(2,120,160).copy()
            finally:fcntl.flock(raw.fd,fcntl.LOCK_UN)
            if packet is None:time.sleep(.001);continue
            if delay_first and packet[0,0,0]==1:time.sleep(delay_first)
            counts=kernel.sum(packet)
            offset=ready.HEADER+(next_sequence%raw.CAPACITY)*ready.SLOT
            fcntl.flock(ready.fd,fcntl.LOCK_EX)
            try:
                start=offset+ready.STAMP.size
                ready.memory[start:start+counts.nbytes]=counts.tobytes()
                ready.STAMP.pack_into(ready.memory,offset,next_sequence+1,dropped,resets)
                produced+=1;struct.pack_into('<Q',ready.memory,lane*8,produced)
            finally:fcntl.flock(ready.fd,fcntl.LOCK_UN)
            next_sequence+=workers
    finally:ready.close();raw.close()


class ParallelDvsSource:
    def __init__(self,ring,kernels,workers=2,delay_first=0.):
        if workers!=2:raise ValueError('This pipeline uses exactly two CPU preparers')
        self.input=ring;self.path=ring.path;self.kernel_path=kernels.path
        self.output_path=Path(str(ring.path)+'.prepared')
        self.stop_path=Path(str(ring.path)+'.prepare-stop');self.stop_path.unlink(missing_ok=True)
        self.ready=PreparedDvsRing(self.output_path,True)
        self.workers=[];self.worker_ids=set();self.delay_first=delay_first
        self.observed_at=0.;self.prepared=None;self.committed=0;self.high_water=0
        self.last_generation=(0,0)

    @property
    def submitted(self):
        fcntl.flock(self.ready.fd,fcntl.LOCK_SH)
        try:return sum(struct.unpack_from('<QQ',self.ready.memory))
        finally:fcntl.flock(self.ready.fd,fcntl.LOCK_UN)

    def start(self):
        context=multiprocessing.get_context('fork')
        for lane in range(2):
            process=context.Process(target=run_dvs_preparer,args=(self.path,self.output_path,self.stop_path,self.kernel_path,lane,2,self.delay_first),name='dvs-frame-'+str(lane))
            process.start();self.workers.append(process);self.worker_ids.add(process.pid)

    def is_ready(self,sequence):
        fcntl.flock(self.ready.fd,fcntl.LOCK_SH)
        try:return self.ready.STAMP.unpack_from(self.ready.memory,self.ready.HEADER+(sequence%self.input.CAPACITY)*self.ready.SLOT)[0]==sequence+1
        finally:fcntl.flock(self.ready.fd,fcntl.LOCK_UN)

    def pop(self,state_pointer,address):
        for worker in self.workers:
            if worker.exitcode is not None:raise RuntimeError('DVS frame preparer exited: '+str(worker.exitcode))
        raw=self.input
        fcntl.flock(raw.fd,fcntl.LOCK_EX)
        try:
            write,read,dropped,resets=raw.HEADER.unpack_from(raw.memory)
            if self.last_generation!=(dropped,resets):
                self.last_generation=(dropped,resets);self.prepared=None;return 2
            if write==read:return 0
            self.high_water=max(self.high_water,min(4,write-read))
            offset=self.ready.HEADER+(read%raw.CAPACITY)*self.ready.SLOT
            fcntl.flock(self.ready.fd,fcntl.LOCK_SH)
            try:
                if self.ready.STAMP.unpack_from(self.ready.memory,offset)!=(read+1,dropped,resets):return 0
                self.prepared=np.frombuffer(self.ready.memory,'<u8',120*160,offset+self.ready.STAMP.size).reshape(120,160).copy()
            finally:fcntl.flock(self.ready.fd,fcntl.LOCK_UN)
            offset=64+(read%raw.CAPACITY)*raw.SLOT_BYTES
            self.observed_at=raw.STAMP.unpack_from(raw.memory,offset)[0];offset+=raw.STAMP.size
            ctypes.memmove(state_pointer,raw.memory[offset:offset+raw.STATE_BYTES],raw.STATE_BYTES)
            offset+=raw.STATE_BYTES
            ctypes.memmove(address,raw.memory[offset:offset+raw.DATA_BYTES],raw.DATA_BYTES)
            raw.HEADER.pack_into(raw.memory,0,write,read+1,dropped,resets)
            self.committed+=1;return 1
        finally:fcntl.flock(raw.fd,fcntl.LOCK_UN)

    def close(self):
        self.stop_path.touch()
        for worker in self.workers:
            worker.join(timeout=3)
            if worker.is_alive():worker.terminate();worker.join(timeout=2)
            if worker.is_alive():worker.kill();worker.join(timeout=2)
        self.ready.close();self.output_path.unlink(missing_ok=True)
