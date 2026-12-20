"""Private Mali OpenCL: full layout upload/kernel/readback vs CPU RAM layout."""
import ctypes as c, json, time, pathlib, numpy as np
lib=c.CDLL(str(pathlib.Path.home()/'.e850-star/vendor-probe/libMali-khadas-r44.so'))
P=c.c_void_p; U=c.c_uint; S=c.c_size_t; I=c.c_int
def bind(name,args,result=I):
    f=getattr(lib,name);f.argtypes=args;f.restype=result;return f
platform=bind('clGetPlatformIDs',[U,c.POINTER(P),c.POINTER(U)])
devices=bind('clGetDeviceIDs',[P,c.c_ulong,U,c.POINTER(P),c.POINTER(U)])
info=bind('clGetDeviceInfo',[P,U,S,P,c.POINTER(S)])
ctx=bind('clCreateContext',[P,U,c.POINTER(P),P,P,c.POINTER(I)],P)
queue=bind('clCreateCommandQueue',[P,P,c.c_ulong,c.POINTER(I)],P)
program=bind('clCreateProgramWithSource',[P,U,c.POINTER(c.c_char_p),c.POINTER(S),c.POINTER(I)],P)
build=bind('clBuildProgram',[P,U,c.POINTER(P),c.c_char_p,P,P])
kernel=bind('clCreateKernel',[P,c.c_char_p,c.POINTER(I)],P)
buffer=bind('clCreateBuffer',[P,c.c_ulong,S,P,c.POINTER(I)],P)
arg=bind('clSetKernelArg',[P,U,S,P])
write=bind('clEnqueueWriteBuffer',[P,P,U,S,S,P,U,P,P])
read=bind('clEnqueueReadBuffer',[P,P,U,S,S,P,U,P,P])
run=bind('clEnqueueNDRangeKernel',[P,P,U,P,c.POINTER(S),P,U,P,P])
finish=bind('clFinish',[P])
def ok(status):
    if status:raise RuntimeError('OpenCL status '+str(status))
p=P();ok(platform(1,c.byref(p),None));dev=P();ok(devices(p,4,1,c.byref(dev),None))
name=c.create_string_buffer(256);ok(info(dev,0x102b,256,name,None))
error=I();context=ctx(None,1,c.byref(dev),None,None,c.byref(error));ok(error.value)
q=queue(context,dev,0,c.byref(error));ok(error.value)
source=c.c_char_p(b'''__kernel void compose(__global const uint *raw,__global const uint *ann,
__global const uint *dvs,__global uint *out){int x=get_global_id(0),y=get_global_id(1);uint v;
if(x>=480)v=raw[(y*480/1080)*640+(x-480)*640/1440]|0xff000000;
else if(y<360)v=raw[(y*480/360)*640+x*640/480]|0xff000000;
else if(y<720)v=ann[((y-360)*480/360)*640+x*640/480]|0xff000000;
else v=dvs[(719-(y-720)*2)*960+x*2];out[y*1920+x]=v;}''')
pr=program(context,1,c.byref(source),None,c.byref(error));ok(error.value)
ok(build(pr,1,c.byref(dev),b'',None,None));k=kernel(pr,b'compose',c.byref(error));ok(error.value)
rng=np.random.default_rng(21)
raw=rng.integers(0,0xffffff,(480,640),dtype=np.uint32)
ann=rng.integers(0,0xffffff,(480,640),dtype=np.uint32)
dvs=rng.integers(0,0xffffffff,(720,960),dtype=np.uint32)
out=np.empty((1080,1920),np.uint32);arrays=[raw,ann,dvs,out];buffers=[]
for n,a in enumerate(arrays):
    b=P(buffer(context,1,a.nbytes,None,c.byref(error)));ok(error.value);buffers.append(b)
    ok(arg(k,n,c.sizeof(P),c.byref(b)))
global_size=(S*2)(1920,1080)
times=[]
for n in range(28):
    a=time.perf_counter()
    for b,arr in zip(buffers[:3],arrays[:3]):ok(write(q,b,1,0,arr.nbytes,arr.ctypes.data,0,None,None))
    b=time.perf_counter();ok(run(q,k,2,None,global_size,None,0,None,None));ok(finish(q))
    d=time.perf_counter();ok(read(q,buffers[3],1,0,out.nbytes,out.ctypes.data,0,None,None));e=time.perf_counter()
    if n>=4:times.append([1000*(b-a),1000*(d-b),1000*(e-d),1000*(e-a)])
reference=np.empty_like(out)
reference[:,:480][:360]=raw[np.arange(360)[:,None]*480//360,np.arange(480)*640//480]|0xff000000
reference[360:720,:480]=ann[np.arange(360)[:,None]*480//360,np.arange(480)*640//480]|0xff000000
reference[720:,:480]=dvs[::-2,::2]
reference[:,480:]=raw[np.arange(1080)[:,None]*480//1080,np.arange(1440)*640//1440]|0xff000000
assert np.array_equal(out,reference),'GPU pixels differ'
# Native comparison includes RAM output writes, same three source surfaces.
native=c.CDLL(str(pathlib.Path.home()/'.e850-star/libresize-xrgb.so'))
native.resize_xrgb.argtypes=[P,I,I,c.c_ssize_t,P,I,I,S,U]
cpu=[]
for n in range(28):
    a=time.perf_counter()
    for src,dst,alpha in [(raw,reference[:,480:],0xff000000),(raw,reference[:360,:480],0xff000000),(ann,reference[360:720,:480],0xff000000),(dvs[::-1],reference[720:,:480],0)]:
        native.resize_xrgb(src.ctypes.data,src.shape[1],src.shape[0],src.strides[0],dst.ctypes.data,dst.shape[1],dst.shape[0],dst.strides[0],alpha)
    if n>=4:cpu.append(1000*(time.perf_counter()-a))
assert np.array_equal(out,reference)
result=dict(device=name.value.decode(),iterations=len(times),gpu_median_ms=dict(zip(['upload','kernel_finish','download','total'],np.median(times,axis=0).tolist())),gpu_p95_total_ms=float(np.percentile(np.array(times)[:,3],95)),native_cpu_median_ms=float(np.median(cpu)),native_cpu_p95_ms=float(np.percentile(cpu,95)),pixels_equal=True,scope='1920x1080 base layout in RAM, no HUD or framebuffer scanout')
print(json.dumps(result,indent=2))
pathlib.Path.home().joinpath('.e850-star/compose-opencl-results.json').write_text(json.dumps(result,indent=2))
