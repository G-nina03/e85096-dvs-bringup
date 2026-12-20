"""Pure numerical native kernels. No camera handles, state or global installation."""
class FastDvsKernels:
    def __init__(self,path):
        self.path=str(path)
        self.lib=ctypes.CDLL(str(path))
        c=ctypes
        self.lib.dvs_sum.argtypes=[c.c_void_p,c.c_void_p]
        self.lib.dvs_polygon.argtypes=[c.c_void_p,c.c_int,c.c_void_p]
        self.lib.dvs_moment.argtypes=[c.c_void_p]+[c.c_double]*4+[c.c_void_p]
        self.lib.dvs_moments3.argtypes=[c.c_void_p]*4
        for name in ('dvs_sum','dvs_polygon','dvs_moment','dvs_moments3'):getattr(self.lib,name).restype=None

    def sum(self,raw):
        raw=np.ascontiguousarray(raw,dtype=np.uint32)
        if raw.shape!=(2,120,160):raise ValueError('DVS input geometry')
        out=np.empty((120,160),np.uint64)
        self.lib.dvs_sum(raw.ctypes.data,out.ctypes.data)
        return out

    def polygon(self,points):
        points=np.ascontiguousarray(points,dtype=np.float64)
        if points.ndim!=2 or points.shape[1]!=2 or not 3<=len(points)<=128 or not np.isfinite(points).all():raise ValueError('DVS polygon')
        out=np.empty((120,160),np.bool_)
        self.lib.dvs_polygon(points.ctypes.data,len(points),out.ctypes.data)
        return out

    def moment(self,counts,center,half):
        grid=np.ascontiguousarray(counts,dtype=np.uint64)
        if grid.shape!=(120,160):raise ValueError('DVS count geometry')
        params=np.asarray([*center,*(half*1.35)],float)
        if not np.isfinite(params).all() or np.any(params[2:]<0):raise ValueError('DVS region geometry')
        out=np.empty(4,np.float64)
        self.lib.dvs_moment(grid.ctypes.data,*params,out.ctypes.data)
        return out

    def moments(self,counts,centers,halfs):
        grid=np.ascontiguousarray(counts,dtype=np.uint64)
        centers=np.ascontiguousarray(centers,dtype=np.float64)
        halfs=np.ascontiguousarray(halfs,dtype=np.float64)
        if grid.shape!=(120,160) or centers.shape!=(3,2) or halfs.shape!=(3,2):raise ValueError('DVS moment geometry')
        if not np.isfinite(centers).all() or not np.isfinite(halfs).all() or np.any(halfs<0):raise ValueError('DVS moment values')
        out=np.empty((3,4),np.float64)
        self.lib.dvs_moments3(grid.ctypes.data,centers.ctypes.data,halfs.ctypes.data,out.ctypes.data)
        return out


def enable_fast_dvs(path):
    global _FAST_DVS
    _FAST_DVS=FastDvsKernels(path)
    return _FAST_DVS
