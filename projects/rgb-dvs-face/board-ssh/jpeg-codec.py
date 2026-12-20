"""Small bounded TurboJPEG wrapper, embedded in both project stream programs."""
import ctypes


class ProjectJPEG:
    def __init__(self,path):
        c=ctypes
        self.lib=c.CDLL(str(path))
        lib=self.lib
        lib.tjInitCompress.restype=lib.tjInitDecompress.restype=c.c_void_p
        lib.tjCompress2.argtypes=[c.c_void_p,c.c_char_p,c.c_int,c.c_int,c.c_int,c.c_int,
                                 c.POINTER(c.c_void_p),c.POINTER(c.c_ulong),c.c_int,c.c_int,c.c_int]
        lib.tjDecompressHeader3.argtypes=[c.c_void_p,c.c_char_p,c.c_ulong]+[c.POINTER(c.c_int)]*4
        lib.tjDecompress2.argtypes=[c.c_void_p,c.c_char_p,c.c_ulong,c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_int,c.c_int]
        lib.tjFree.argtypes=[c.c_void_p]
        lib.tjDestroy.argtypes=[c.c_void_p]
        lib.tjGetErrorStr2.argtypes=[c.c_void_p]
        lib.tjGetErrorStr2.restype=c.c_char_p
        self.encoder=lib.tjInitCompress()
        self.decoder=lib.tjInitDecompress()
        if not self.encoder or not self.decoder:
            raise RuntimeError('JPEG context allocation failed')

    def fail(self,handle):
        raise ValueError('JPEG: '+self.lib.tjGetErrorStr2(handle).decode(errors='replace'))

    def encode(self,pixels,width,height,quality=85):
        if (len(pixels)!=width*height*3 or not (0<width<=960 and 0<height<=720)
                or not isinstance(quality,int) or not 1<=quality<=100):
            raise ValueError('Invalid JPEG input geometry')
        pointer=ctypes.c_void_p()
        size=ctypes.c_ulong()
        try:
            # TJPF_BGR=1, TJSAMP_420=2, TJFLAG_FASTDCT=2048.
            result=self.lib.tjCompress2(self.encoder,pixels,width,width*3,height,1,
                                       ctypes.byref(pointer),ctypes.byref(size),2,quality,2048)
            if result:
                self.fail(self.encoder)
            if not 0<size.value<=width*height*3+1024:
                raise ValueError('Oversized JPEG output')
            return ctypes.string_at(pointer,size.value)
        finally:
            if pointer.value:
                self.lib.tjFree(pointer)

    def decode(self,jpeg,width,height):
        if not (0<width<=960 and 0<height<=720) or len(jpeg)>width*height*3+1024:
            raise ValueError('Invalid JPEG packet size')
        actual_w,actual_h,subsampling,colorspace=(ctypes.c_int() for _ in range(4))
        if self.lib.tjDecompressHeader3(self.decoder,jpeg,len(jpeg),ctypes.byref(actual_w),
                                       ctypes.byref(actual_h),ctypes.byref(subsampling),ctypes.byref(colorspace)):
            self.fail(self.decoder)
        if (actual_w.value,actual_h.value)!=(width,height):
            raise ValueError('JPEG dimensions do not match negotiated video')
        output=ctypes.create_string_buffer(width*height*3)
        if self.lib.tjDecompress2(self.decoder,jpeg,len(jpeg),output,width,width*3,height,1,2048|256):
            self.fail(self.decoder)
        return output.raw

    def close(self):
        self.lib.tjDestroy(self.encoder)
        self.lib.tjDestroy(self.decoder)
