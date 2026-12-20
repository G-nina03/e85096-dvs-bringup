#include <stdint.h>
#include <math.h>
#include <string.h>
#include <stdlib.h>

void dvs_sum(const uint32_t *a,uint64_t *out) {
    for(int i=0;i<19200;i++)out[i]=(uint64_t)a[i]+a[19200+i];
}

void dvs_polygon(const double *p,int n,uint8_t *mask) {
    memset(mask,0,19200);
    if(n<3||n>128)return;
    double lx=p[0],hx=p[0],ly=p[1],hy=p[1];
    for(int i=1;i<n;i++){lx=fmin(lx,p[2*i]);hx=fmax(hx,p[2*i]);ly=fmin(ly,p[2*i+1]);hy=fmax(hy,p[2*i+1]);}
    int x0=fmax(0,fmin(160,floor(lx/6))),x1=fmax(0,fmin(160,ceil(hx/6)));
    int y0=fmax(0,fmin(120,floor(ly/6))),y1=fmax(0,fmin(120,ceil(hy/6)));
    for(int y=y0;y<y1;y++)for(int x=x0;x<x1;x++){
        double xx=x*6+3,yy=y*6+3;int inside=0;
        for(int i=0;i<n;i++){int j=(i+1)%n;double ay=p[2*i+1],by=p[2*j+1],dy=by-ay;
            if(fabs(dy)>1e-9&&((ay>yy)!=(by>yy))&&xx<(p[2*j]-p[2*i])*(yy-ay)/dy+p[2*i])inside^=1;}
        mask[y*160+x]=inside;
    }
}

static uint64_t select_value(uint64_t *v,int n,int k){
    int lo=0,hi=n-1;
    while(lo<hi){uint64_t pivot=v[(lo+hi)/2];int i=lo,j=hi;
        while(i<=j){while(v[i]<pivot)i++;while(v[j]>pivot)j--;if(i<=j){uint64_t t=v[i];v[i++]=v[j];v[j--]=t;}}
        if(k<=j)hi=j;else if(k>=i)lo=i;else break;
    }return v[k];
}

/* Stateless per-region centroid; tracking state remains in the ordered owner. */
void dvs_moment(const uint64_t *grid,double cx,double cy,double wx,double wy,double *out){
    int x0=fmax(0,(int)(cx-wx)),x1=fmin(160,(int)(cx+wx+1));
    int y0=fmax(0,(int)(cy-wy)),y1=fmin(120,(int)(cy+wy+1));
    memset(out,0,4*sizeof(double));
    if(x1<=x0||y1<=y0)return;
    uint64_t values[19200];int n=0;
    for(int y=y0;y<y1;y++)for(int x=x0;x<x1;x++)values[n++]=grid[y*160+x];
    double floor=(double)select_value(values,n,n/2);
    if(!(n&1))floor=(floor+(double)select_value(values,n,n/2-1))*.5;
    double total=0,sx=0,sy=0;int positive=0;
    for(int y=y0;y<y1;y++)for(int x=x0;x<x1;x++){
        double w=fmax(0,(double)grid[y*160+x]-floor);
        total+=w;sx+=w*(x+.5);sy+=w*(y+.5);positive+=w>0;
    }
    out[0]=total;out[1]=positive;
    if(total>0){out[2]=sx/total;out[3]=sy/total;}
}
void dvs_moments3(const uint64_t *grid,const double *centers,const double *halfs,double *out){
    for(int i=0;i<3;i++)dvs_moment(grid,centers[2*i],centers[2*i+1],halfs[2*i]*1.35,halfs[2*i+1]*1.35,out+4*i);
}
