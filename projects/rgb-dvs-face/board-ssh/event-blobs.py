"""Global DVS activity clusters with optional OV landmark labels.

Events are ingested on every 20 ms bin, even if no OV face is available.
An OV anchor names a matching cluster; subsequent motion is DVS-only until
the next anchor. These are activity clusters, not verified anatomical parts.
"""


class DvsBlobTracker:
    LABELS = ('left_eye','right_eye','mouth','nose')

    def __init__(self, shape=(120,160)):
        self.shape = shape
        self.background = np.ones(shape,np.float32)
        self.bins = 0
        self.next_id = 1
        self.tracks = {}
        self.anchor_regions = {}
        self.anchor_at = 0.0
        self.last_label_centers = {}
        self.global_activity = False
        self.total_clusters = 0

    @staticmethod
    def _inside(point,polygon):
        x,y = point
        inside = False
        for a,b in zip(polygon,np.roll(polygon,-1,axis=0)):
            if (a[1]>y)!=(b[1]>y):
                crossing=(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]
                if x<crossing:
                    inside=not inside
        return inside

    @staticmethod
    def _components(active,excess,polarity):
        yy,xx=np.nonzero(active)
        count=len(yy)
        if count==0:
            return []
        indexes=np.full(active.shape,-1,np.int32)
        indexes[yy,xx]=np.arange(count)
        parent=np.arange(count)

        def root(i):
            while parent[i]!=i:
                parent[i]=parent[parent[i]]
                i=parent[i]
            return i

        for i,(y,x) in enumerate(zip(yy,xx)):
            for dy,dx in ((0,-1),(-1,-1),(-1,0),(-1,1)):
                v,w=y+dy,x+dx
                if 0<=v<active.shape[0] and 0<=w<active.shape[1]:
                    j=indexes[v,w]
                    if j>=0:
                        parent[root(i)]=root(int(j))
        groups={}
        for i,(y,x) in enumerate(zip(yy,xx)):
            key=root(i)
            item=groups.setdefault(key,[0.,0.,0.,0,0,0,0,0,0])
            weight=float(excess[y,x])
            item[0]+=weight;item[1]+=weight*(x+.5);item[2]+=weight*(y+.5)
            item[3]+=1
            item[4]=min(item[4],x) if item[3]>1 else x
            item[5]=max(item[5],x)
            item[6]=min(item[6],y) if item[3]>1 else y
            item[7]=max(item[7],y)
            item[8]+=int(polarity[0,y,x])-int(polarity[1,y,x])
        out=[]
        for mass,sx,sy,area,x0,x1,y0,y1,balance in groups.values():
            if area>=3 and mass>=30:
                out.append(dict(center=np.array([sx/mass,sy/mass]),
                                box=(x0,y0,x1+1,y1+1),area=int(area),
                                mass=mass,polarity_balance=int(balance)))
        return sorted(out,key=lambda item:item['mass'],reverse=True)[:64]

    def anchor(self, regions, now):
        """Name existing tracks using OV polygons in native DVS coordinates."""
        self.anchor_regions={name:np.asarray(poly,float)/6 for name,poly in regions.items()}
        self.anchor_at=now
        for track in self.tracks.values():
            track['label']=None
        used=set()
        for name,poly in self.anchor_regions.items():
            candidates=[t for t in self.tracks.values()
                        if t['id'] not in used and now-t['seen']<=.12
                        and self._inside(t['center'],poly)]
            if candidates:
                selected=max(candidates,key=lambda t:t['mass'])
                selected['label']=name
                self.last_label_centers[name]=selected['center'].copy()
                used.add(selected['id'])
            else:
                self.last_label_centers[name]=poly.mean(axis=0)

    def _assign_seed(self,track,now):
        if now-self.anchor_at>1.5:
            return
        occupied={item['label'] for item in self.tracks.values()
                  if item['id']!=track['id'] and item['label'] is not None}
        candidates=[]
        for name,poly in self.anchor_regions.items():
            if name in occupied:
                continue
            center=self.last_label_centers[name]
            distance=float(np.linalg.norm(track['center']-center))
            if self._inside(track['center'],poly) or distance<=4:
                candidates.append((distance,name))
        if candidates:
            track['label']=min(candidates)[1]

    def step(self,polarity,now):
        event=np.asarray(polarity)
        if event.shape!=(2,*self.shape) or not np.issubdtype(event.dtype,np.integer):
            raise ValueError('expected two 120x160 event polarities')
        counts=event[0].astype(np.float32)
        counts+=event[1]
        if not np.isfinite(counts).all():
            raise ValueError('nonfinite DVS counts')
        if self.bins==0:
            self.background[:]=counts+1
        excess=np.maximum(counts-self.background,0)
        active=(counts>=self.background*2.5+8)&(excess>=8)
        active_count=int(np.count_nonzero(active))
        self.global_activity=active_count>300
        # A transient should not immediately become the background.
        factor=np.where(active,.005,.05)
        self.background+=factor*(counts-self.background)
        self.bins+=1
        for ident in tuple(self.tracks):
            if now-self.tracks[ident]['seen']>.3:
                del self.tracks[ident]
        if self.bins<25 or self.global_activity:
            return []
        if active_count>150:
            # Bound Python component work during broad but sub-global change.
            locations=np.flatnonzero(active)
            strongest=np.argpartition(excess.flat[locations],-150)[-150:]
            reduced=np.zeros_like(active)
            reduced.flat[locations[strongest]]=True
            active=reduced
        components=self._components(active,excess,event)
        self.total_clusters+=len(components)
        pairs=[]
        for ident,track in self.tracks.items():
            dt=max(0,min(.12,now-track['seen']))
            predicted=track['center']+track['velocity']*dt
            for index,part in enumerate(components):
                delta=predicted-part['center']
                distance2=float(delta[0]*delta[0]+delta[1]*delta[1])
                radius2=max(25,4*max(track['area'],part['area']))
                if distance2<=radius2:
                    pairs.append((distance2,ident,index))
        used_tracks=set();used_parts=set()
        for _,ident,index in sorted(pairs):
            if ident in used_tracks or index in used_parts:
                continue
            track=self.tracks[ident];part=components[index]
            dt=max(.02,min(.12,now-track['seen']))
            measured=(part['center']-track['center'])/dt
            track['velocity']=.65*track['velocity']+.35*measured
            track['center']=.3*track['center']+.7*part['center']
            track['box']=part['box'];track['area']=part['area']
            track['mass']=part['mass'];track['polarity_balance']=part['polarity_balance']
            track['seen']=now
            if track['label']:
                self.last_label_centers[track['label']]=track['center'].copy()
            used_tracks.add(ident);used_parts.add(index)
        for index,part in enumerate(components):
            if index in used_parts or len(self.tracks)>=32:
                continue
            ident=self.next_id;self.next_id+=1
            track=dict(id=ident,center=part['center'],velocity=np.zeros(2),
                       box=part['box'],area=part['area'],mass=part['mass'],
                       polarity_balance=part['polarity_balance'],seen=now,label=None)
            self.tracks[ident]=track
            self._assign_seed(track,now)
        return components

    def labeled(self,now):
        return {t['label']:t for t in self.tracks.values()
                if t['label'] is not None and now-t['seen']<=.12}
