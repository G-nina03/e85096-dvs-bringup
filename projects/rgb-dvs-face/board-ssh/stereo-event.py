"""Depth-aware OV to DVS registration and continuous event-region tracking.

The output is an event-activity motion estimate. It is not an anatomical
velocity, blink classifier, gaze estimate, or abnormality diagnosis.
"""
from collections import deque


class StereoMapper:
    def __init__(self, data):
        self.rgb_k = np.asarray(data['rgb_K'], float)
        self.event_k = np.asarray(data['event_K'], float)
        self.rgb_d = np.asarray(data['rgb_distortion'], float)
        self.event_d = np.asarray(data['event_distortion'], float)
        self.rotation = np.asarray(data['rgb_to_event_R'], float)
        self.translation = np.asarray(data['rgb_to_event_T_mm'], float)
        if (self.rgb_k.shape != (3, 3) or self.event_k.shape != (3, 3)
                or self.rgb_d.shape != (5,) or self.event_d.shape != (5,)
                or self.rotation.shape != (3, 3) or self.translation.shape != (3,)
                or not all(np.isfinite(q).all() for q in
                           (self.rgb_k, self.event_k, self.rgb_d, self.event_d,
                            self.rotation, self.translation))
                or min(self.rgb_k[0,0], self.rgb_k[1,1],
                       self.event_k[0,0], self.event_k[1,1]) <= 0
                or abs(np.linalg.det(self.rotation)-1) > .05):
            raise ValueError('invalid stereo camera matrices')

    @staticmethod
    def distort(q, d):
        x, y = q[..., 0], q[..., 1]
        r2 = x*x+y*y
        radial = 1+d[0]*r2+d[1]*r2*r2+d[4]*r2*r2*r2
        return np.stack((x*radial+2*d[2]*x*y+d[3]*(r2+2*x*x),
                         y*radial+d[2]*(r2+2*y*y)+2*d[3]*x*y), axis=-1)

    def project(self, points, depth_mm):
        p = np.asarray(points, float).reshape(-1,2)
        if not np.isfinite(p).all() or not 200 <= depth_mm <= 2000:
            raise ValueError('invalid face geometry or depth')
        measured = (p-self.rgb_k[:2,2]) / np.diag(self.rgb_k)[:2]
        q = measured.copy()
        for _ in range(12):
            error = self.distort(q, self.rgb_d)-measured
            q -= error
        ray = np.column_stack((q, np.ones(len(q))))*depth_mm
        xyz = ray@self.rotation.T+self.translation
        if np.any(xyz[:,2] <= 0):
            raise ValueError('stereo points behind DVS')
        event = self.distort(xyz[:,:2]/xyz[:,2:3], self.event_d)
        result = event * np.diag(self.event_k)[:2]+self.event_k[:2,2]
        if not np.isfinite(result).all():
            raise ValueError('invalid stereo projection')
        return result*2  # calibration uses 480x360, compositor uses 960x720


class EventRegionTracker:
    """One DVS stream feeds three independent local event activity trackers."""
    def __init__(self):
        self.centers = np.zeros((3,2), float)  # 6-pixel DVS cell coordinates
        self.anchor_centers = np.zeros((3,2), float)
        self.half_sizes = np.ones((3,2), float)
        self.displacement = np.zeros((3,2), float)
        self.velocity = np.zeros((3,2), float)
        self.event_strength = np.zeros(3, float)
        self.last_measurement = np.zeros(3, float)
        self.last_centroid = np.full((3,2),np.nan)
        self.common_velocity = np.zeros(2, float)
        self.relative_velocity = np.zeros((3,2), float)
        self.common_valid = False
        self.anchor_at = 0.0
        self.ready = False

    def anchor(self, polygons, now):
        for i, polygon in enumerate(polygons[:3]):
            lo, hi = np.min(polygon,axis=0)/6, np.max(polygon,axis=0)/6
            self.anchor_centers[i] = (lo+hi)/2
            self.half_sizes[i] = np.maximum((hi-lo)/2, 2)
        # An OV update corrects drift, while a small accumulated DVS shift is
        # retained to avoid a visible jump between the unsynchronized streams.
        if self.ready and now-self.anchor_at < 1.2:
            delta = np.clip(self.centers-self.anchor_centers, -2, 2)
            self.centers[:] = self.anchor_centers + delta*.25
        else:
            self.centers[:] = self.anchor_centers
            self.velocity.fill(0)
        self.last_centroid.fill(np.nan)
        self.last_measurement.fill(0)
        self.anchor_at = now
        self.ready = True

    def step(self, counts, now, global_motion=False):
        if not self.ready:
            return
        native_moments=None
        if _FAST_DVS is not None and not global_motion:
            counts=np.ascontiguousarray(counts)
            if _DVS_FEATURE_POOL is not None:
                jobs=[_DVS_FEATURE_POOL.submit(_FAST_DVS.moment,counts,self.centers[i].copy(),self.half_sizes[i].copy()) for i in range(3)]
                native_moments=[job.result() for job in jobs]
            else:native_moments=_FAST_DVS.moments(counts,self.centers,self.half_sizes)
        for i in range(3):
            cx, cy = self.centers[i]
            wx, wy = self.half_sizes[i]*1.35
            x0 = max(0, int(cx-wx)); x1 = min(160, int(cx+wx+1))
            y0 = max(0, int(cy-wy)); y1 = min(120, int(cy+wy+1))
            patch = counts[y0:y1,x0:x1]
            if patch.size == 0 or global_motion:
                self.velocity[i] *= .8
                self.last_centroid[i] = np.nan
                continue
            # Remove broad background activity so a face edge is more likely
            # to dominate. No event is interpreted as a static face feature.
            if native_moments is not None:
                total,positive,mx,my = native_moments[i]
                measured=np.array([mx,my])
            else:
                floor = float(np.median(patch))
                weight = np.maximum(patch.astype(float)-floor, 0)
                total = float(weight.sum())
                positive=np.count_nonzero(weight)
                if total>0:
                    yy, xx = np.indices(weight.shape)
                    measured=np.array([float((weight*(xx+x0+.5)).sum()/total),
                                       float((weight*(yy+y0+.5)).sum()/total)])
            self.event_strength[i] = total
            if total < 40 or positive < 3:
                self.velocity[i] *= .8
                if now-self.last_measurement[i] > .12:
                    self.last_centroid[i] = np.nan
                continue
            previous = self.centers[i].copy()
            recent = now-self.last_measurement[i] <= .12
            shift = measured-self.last_centroid[i] if recent else np.zeros(2)
            # A jump to another facial edge is not a continuous track.
            if not np.isfinite(shift).all() or np.linalg.norm(shift)>max(1.8,self.half_sizes[i].max()*.8):
                shift = np.zeros(2)
            self.last_centroid[i] = measured
            proposal = previous + np.clip(shift,-1.2,1.2)*.7
            # Event blobs can switch from one eyelid edge to the other. Never
            # let that carry a region arbitrarily far from its OV identity.
            limit = np.maximum(3, self.half_sizes[i]*.75)
            self.centers[i] = self.anchor_centers[i] + np.clip(
                proposal-self.anchor_centers[i], -limit, limit)
            dt = max(.02, min(.2, now-max(self.last_measurement[i],now-.02)))
            instant = (self.centers[i]-previous)*6/dt
            self.velocity[i] = .75*self.velocity[i]+.25*instant
            self.last_measurement[i] = now
        self.displacement[:] = (self.centers-self.anchor_centers)*6
        # When all three regions have recent events, their median movement is
        # a rough common head-motion component. One changing eye is an outlier.
        recent = (now-self.last_measurement <= .06) & (self.event_strength >= 40)
        self.common_valid = bool(np.all(recent))
        if self.common_valid:
            self.common_velocity[:] = np.median(self.velocity,axis=0)
            self.relative_velocity[:] = self.velocity-self.common_velocity
        else:
            self.common_velocity.fill(0)
            self.relative_velocity[:] = self.velocity


class StereoEventFusion(EventFusion):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stereo_config = Path('/home/ina/.e850-dual/fusion-stereo.json')
        self.stereo_stamp = None
        self.stereo_profile = None
        self.stereo_file_seen = False
        self.mapper = None
        self.region_tracker = EventRegionTracker()
        self.blobs = DvsBlobTracker()
        self.activity_pilot = DvsActivityPilot()
        self.part_states = FacePartStates()
        self.fine_motion = FineEventMotion()
        self.fine_indices = None
        self.fine_sizes = None
        self.blob_acc = np.zeros((2,120,160),np.uint32)
        self.blob_pending = 0
        self.global_blob_tracking = True
        self.max_bins_per_poll = 16
        self.event_trace = deque(maxlen=3000)  # 60 seconds at 20 ms/bin
        self.depth_mm = None
        self.tracked_bins = 0
        self.rgb_anchor_regions = None
        self.event_anchor_polygons = None
        self.face_reference_mask = None
        self.last_ov_anchor_at = None
        self.last_roi_shift = np.zeros((3,2),float)

    def suppress(self, status=None, drop_geometry=False):
        super().suppress(status,drop_geometry)
        if drop_geometry and hasattr(self,'region_tracker'):
            self.activity_pilot.reset()
            self.part_states.reset()
            self.fine_motion.reset()
            self.fine_indices = None
            self.region_tracker.ready = False
            self.region_tracker.displacement.fill(0)
            self.region_tracker.velocity.fill(0)
            self.region_tracker.relative_velocity.fill(0)
            self.region_tracker.common_velocity.fill(0)
            self.region_tracker.common_valid = False

    def reload(self, now):
        try:
            stamp = self.stereo_config.stat().st_mtime_ns
        except FileNotFoundError:
            self.stereo_file_seen = False
            self.mapper = None
            return super().reload(now)
        self.stereo_file_seen = True
        profile = (self.rgb_profile,self.flipped,self.rgb_size)
        if self.stereo_stamp == stamp and self.stereo_profile == profile:
            return
        try:
            data = json.loads(self.stereo_config.read_text())
            if (data.get('version') != 1 or not data.get('validation_passed')
                    or data.get('rgb_size') != list(self.rgb_size)
                    or data.get('dvs_size') != [480,360]
                    or data.get('rgb_profile') != self.rgb_profile
                    or data.get('dvs_vertical_flip') != self.flipped
                    or data.get('held_out_depth_span_mm', 0) < 50
                    or max(row['rms_px'] for row in data['held_out']) > 5):
                raise ValueError('stereo profile, orientation or held-out validation mismatch')
            mapper = StereoMapper(data)
            self.mapper = mapper
            self.calibration = data
            self.matrix = np.eye(3)  # compatibility flag for the compositor
            self.stereo_stamp = stamp
            self.stereo_profile = profile
            self.region_tracker = EventRegionTracker()
            self.blobs = DvsBlobTracker()
            self.activity_pilot.reset()
            self.blob_acc.fill(0)
            self.blob_pending = 0
            self.event_trace.clear()
            self.last_ov_anchor_at = None
            self.last_roi_shift.fill(0)
            self.detector = BurstDetector()
            self.rois = None
            self.history.clear()
            self.status = 'WAITING FOR FACE'
            print('FUSION stereo calibration loaded; held-out DVS half-res RMS '
                  +str([round(x['rms_px'],2) for x in data['held_out']]),flush=True)
        except (ValueError, KeyError, TypeError) as error:
            self.mapper = None
            self.matrix = None
            self.stereo_stamp = stamp
            self.stereo_profile = profile
            self.suppress('CALIBRATION INVALID',drop_geometry=True)
            print('FUSION stereo calibration rejected: '+str(error),flush=True)

    def landmarks(self, tracker, now):
        if self.mapper is None:
            if self.stereo_file_seen:
                self.suppress('CALIBRATION INVALID',drop_geometry=True)
                return
            return super().landmarks(tracker, now)
        if (tracker.points is None or tracker.points.shape != (98,2)
                or not np.isfinite(tracker.points).all()
                or now-tracker.anchor_at > .9):
            if not self.region_tracker.ready or now-self.region_tracker.anchor_at > 1.5:
                self.suppress('WAITING FOR FACE',drop_geometry=True)
            return
        if (self.last_ov_anchor_at == tracker.anchor_at
                and self.region_tracker.ready):
            return
        points = tracker.points.copy()
        self.part_states.anchor(points, tracker.anchor_at)
        eye_a = points[60:68].mean(axis=0)
        eye_b = points[68:76].mean(axis=0)
        eye_distance = float(np.linalg.norm(eye_a-eye_b))
        if eye_distance < 10:
            return
        # The 63 mm inter-pupillary prior is approximate. It chooses a point
        # along an epipolar line; DVS events continue tracking between anchors.
        self.depth_mm = float(self.mapper.rgb_k[0,0]*63/eye_distance)
        if not 400 <= self.depth_mm <= 850:
            self.suppress('OUTSIDE CALIBRATED DEPTH',drop_geometry=True)
            self.region_tracker.ready = False
            return
        self.current_center = (eye_a+eye_b)/2
        regions = []
        for first,end,padding in ((60,68,4),(68,76,4),(76,96,5)):
            p = points[first:end]
            lo,hi = p.min(axis=0)-padding,p.max(axis=0)+padding
            regions.append(np.array([lo,[hi[0],lo[1]],hi,[lo[0],hi[1]]]))
        face = points[:33]
        lo,hi = face.min(axis=0),face.max(axis=0)
        face_rect = np.array([lo,[hi[0],lo[1]],hi,[lo[0],hi[1]]])
        try:
            nose = points[51:60]
            nlo,nhi = nose.min(axis=0)-5,nose.max(axis=0)+5
            nose_rect=np.array([nlo,[nhi[0],nlo[1]],nhi,[nlo[0],nhi[1]]])
            nose_poly=self.mapper.project(nose_rect,self.depth_mm)
            nose_mask=polygon_mask(nose_poly)
            polygons = [self.mapper.project(p,self.depth_mm) for p in regions]
            tight = []
            for first,end in ((60,68),(68,76),(88,96)):
                p = points[first:end]
                a,b = p.min(0)-1,p.max(0)+1
                box = np.array([a,[b[0],a[1]],b,[a[0],b[1]]])
                tight.append(polygon_mask(self.mapper.project(box,self.depth_mm)))
            fine_sizes = np.array([mask.sum() for mask in tight])
            if np.any(fine_sizes<2):
                self.fine_indices = None
            else:
                self.fine_indices = [np.nonzero(mask) for mask in tight]
                self.fine_sizes = fine_sizes
            face_poly = self.mapper.project(face_rect,self.depth_mm)
            masks = [polygon_mask(p) for p in polygons]
            reference = polygon_mask(face_poly)
            for mask in masks:
                reference &= ~mask
            if getattr(self,'low_latency',False):reference &= ~nose_mask
            sizes = np.array([np.count_nonzero(m) for m in (*masks,reference)])
            if (np.any(sizes[:3]<4) or sizes[3]<10
                    or not np.all((np.asarray(polygons)>=-12)
                                  & (np.asarray(polygons)<=[972,732]))):
                raise ValueError('face outside shared camera view')
            areas = sizes*(36*.02)
            indices = [np.nonzero(m) for m in (*masks,reference)]
            self.rois = (now,regions,polygons,masks,reference,True,areas,indices)
            self.rgb_anchor_regions = [p.copy() for p in regions]
            self.event_anchor_polygons = [p.copy() for p in polygons]
            self.face_reference_mask = polygon_mask(face_poly)
            if getattr(self,'low_latency',False):
                self.face_reference_mask &= ~nose_mask
                self.nose_indices=np.nonzero(nose_mask)
                self.nose_area=max(1,int(nose_mask.sum()))*36*.02
                self.nose_region_rgb=nose_rect.copy()
                if not hasattr(self,'nose_detector'):
                    self.nose_detector=BurstDetector(1);self.nose_urgent_until=0.
            self.region_tracker.anchor(polygons,now)
            self.last_roi_shift.fill(0)
            self.blobs.anchor(dict(zip(DvsBlobTracker.LABELS,
                                       [polygons[0],polygons[1],polygons[2],nose_poly])),now)
            self.last_ov_anchor_at = tracker.anchor_at
            self.status = 'DVS TRACKING'
        except ValueError:
            self.suppress('OUTSIDE SHARED VIEW',drop_geometry=True)
            self.region_tracker.ready = False

    def poll(self, now):
        self.reload(now)
        if self.mapper is None:
            if not self.stereo_file_seen:
                return super().poll(now)
            # Keep draining live DVS even before RGB metadata/calibration is
            # ready. Region analysis remains suppressed until geometry exists.
        if self.rois is not None and now-self.region_tracker.anchor_at > 1.5:
            self.suppress('WAITING FOR FACE',drop_geometry=True)
            self.region_tracker.ready = False
        for _ in range(self.max_bins_per_poll):
            result = self.lib.dvs_act_bin(ctypes.byref(self.state),self.acc.ctypes.data)
            if result == 0:
                break
            if result != 1:
                self.region_tracker.ready = False
                self.blob_acc.fill(0)
                self.blob_pending = 0
                self.suppress('DVS RESET',drop_geometry=True)
                continue
            observer = getattr(self, 'bin_observer', None)
            if observer is not None:
                observer(self.state, self.acc, now, self.flipped)
            counts = self.lib.dvs_prepared_counts() if hasattr(self.lib,'dvs_prepared_counts') else self.acc.sum(axis=0,dtype=np.uint64)
            self.bins += 1
            self.events += int(counts.sum())
            self.last_event_at = now
            self.clock_age_ms = (now-self.bin_time())*1000
            if self.flipped:
                counts = counts[::-1]
            if self.global_blob_tracking:
                self.blob_acc += self.acc[:,::-1,:] if self.flipped else self.acc
                self.blob_pending += 1
                if self.blob_pending == 2:
                    self.blobs.step(self.blob_acc,now)
                    self.blob_acc.fill(0)
                    self.blob_pending = 0
            if self.rois is None or not self.region_tracker.ready:
                self.activity_pilot.reset()
                self._trace_bin(now,False)
                continue
            # The reconstructed clock is diagnostic only: healthy live bins
            # have reached -200 ms while their receiver arrival is current.
            # The DVS stream itself supplies fresh 20 ms bins, and no RGB
            # exposure synchronization is claimed here.
            _,_,_,masks,reference,_,areas,indices = self.rois
            totals = np.array([int(counts[index].sum()) for index in indices[:3]])
            self.rates = totals/areas[:3]
            reference_rate = float(counts[indices[3]].sum())/areas[3]
            self.active,self.global_activity = self.detector.step(
                self.rates,totals,reference_rate,now,True)
            if getattr(self,'low_latency',False):
                if not hasattr(self,'urgent_until'):self.urgent_until=np.zeros(3)
                strong=(self.rates>self.detector.threshold*2)&(totals>=120)
                if self.detector.valid and not self.global_activity:self.urgent_until[strong]=now+.08
                else:self.urgent_until.fill(0)
                if hasattr(self,'nose_detector'):
                    nose_total=int(counts[self.nose_indices].sum())
                    nose_rate=np.array([nose_total/self.nose_area])
                    self.nose_detector.step(nose_rate,np.array([nose_total]),reference_rate,now,not self.global_activity)
                    if self.nose_detector.valid and not self.global_activity:
                        if nose_total>=120 and nose_rate[0]>self.nose_detector.threshold[0]*2:self.nose_urgent_until=now+.08
                    else:self.nose_urgent_until=0.
            self.activity_pilot.step(
                self.rates,self.detector.mean,
                self.detector.valid and not self.global_activity)
            if self.fine_indices is not None:
                # Normalize mask area: an opening mouth must not look active
                # merely because its ROI now contains more sensor cells.
                fine_counts = [float(counts[index].sum())*12/size
                               for index,size in zip(self.fine_indices,self.fine_sizes)]
                self.fine_motion.step(fine_counts, not self.global_activity)
            self.region_tracker.step(counts,now,self.global_activity)
            self.tracked_bins += 1
            self._follow_events(now)
            confirmed = self.detector.hits >= 2
            starts = confirmed & (now >= self.count_after)
            self.count_after[confirmed] = now+.25
            self.bursts_by_region += starts
            self.alerts += int(starts.sum())
            self.display_ratios[:] = np.where(self.active,self.detector.peak,self.detector.ratios)
            np.maximum(self.peak_ratios,self.detector.ratios,out=self.peak_ratios)
            self.status = ('GLOBAL ACTIVITY - SUPPRESSED' if self.global_activity
                           else 'BASELINE WARMUP' if not self.detector.valid
                           else 'DVS TRACKING')
            self._trace_bin(now,True)
        if now-self.last_event_at > .2:
            self.suppress('NO RECENT DVS EVENTS')
        if now >= self.next_status:
            self.next_status = now+.5
            payload = dict(status=self.status,bins=self.bins,events=self.events,
                           tracked_bins=self.tracked_bins,bursts=self.alerts,
                           active=self.active.tolist(),display_ratios=self.display_ratios.tolist(),
                           event_displacement_px=self.region_tracker.displacement.tolist(),
                           event_velocity_px_s=self.region_tracker.velocity.tolist(),
                           common_event_velocity_px_s=self.region_tracker.common_velocity.tolist(),
                           relative_event_velocity_px_s=self.region_tracker.relative_velocity.tolist(),
                           common_event_velocity_valid=self.region_tracker.common_valid,
                           global_blob_count=len(self.blobs.tracks),
                           named_blob_tracks={name:dict(
                               center_dvs_px=(item['center']*6).round(1).tolist(),
                               velocity_dvs_px_s=(item['velocity']*6).round(1).tolist(),
                               activity=float(item['mass']))
                               for name,item in self.blobs.labeled(now).items()},
                           pilot_eye_region_activity=self.activity_pilot.eye,
                           pilot_mouth_region_activity=self.activity_pilot.mouth,
                           pilot_activity_is_diagnosis=False,
                           fine_region_change=self.fine_motion.active.tolist(),
                           fine_region_ratios=self.fine_motion.ratios.tolist(),
                           part_open_closed=self.part_states.states,
                           part_aperture_ratios=self.part_states.apertures.tolist(),
                           part_state_source='RGB landmark aperture; DVS indicates local change only',
                           depth_estimate_mm=self.depth_mm,clock_age_ms=self.clock_age_ms,
                           clock_age_source=getattr(self,'clock_age_source','decoder-derived clock, diagnostic only'),
                           rgb_exposure_synchronized=False,updated_monotonic=now)
            self.publish('fusion-status.json',json.dumps(payload,allow_nan=False).encode())
            self.peak_ratios.fill(0)
        if now-self.stats_at >= 5:
            elapsed=now-self.stats_at
            print(f'FUSION stereo {self.status}; {self.tracked_bins} tracked bins; '
                  f'events {self.events}; bursts {self.alerts}; '
                  f'depth {self.depth_mm}; event velocity '
                  f'{np.round(self.region_tracker.velocity,1).tolist()}',flush=True)
            self.stats_at=now

    def _trace_bin(self,now,valid):
        names=self.blobs.labeled(now)
        mask=0
        centers=[]
        for i,name in enumerate(DvsBlobTracker.LABELS):
            if name in names:
                mask|=1<<i
                centers.extend(names[name]['center']*6)
            else:
                centers.extend((0.,0.))
        rates=self.rates if valid else np.zeros(3)
        active=self.active.astype(int) if valid else np.zeros(3,int)
        common=self.region_tracker.common_velocity if valid else np.zeros(2)
        age=now-self.last_ov_anchor_at if self.last_ov_anchor_at is not None else -1
        self.event_trace.append((now,*rates,*active,*common,
                                 int(self.blobs.global_activity),len(self.blobs.tracks),
                                 mask,*centers,age,
                                 int(self.activity_pilot.eye),
                                 int(self.activity_pilot.mouth)))

    def _follow_events(self, now):
        """Move the next bin's ROIs using DVS measurements, without OV inference."""
        if self.event_anchor_polygons is None or self.rois is None:
            return
        shift = self.region_tracker.displacement.copy()
        # ROIs are 6-pixel DVS cells. Rebuilding four full masks for every
        # 20 ms bin starves the HDMI loop. A sub-half-cell motion keeps the
        # existing mask; the event tracker still follows every bin.
        if np.max(np.abs(shift-self.last_roi_shift)) < 3:
            return
        polygons = [p+shift[i] for i,p in enumerate(self.event_anchor_polygons)]
        masks = [polygon_mask(p) for p in polygons]
        reference = self.face_reference_mask.copy()
        for mask in masks:
            reference &= ~mask
        sizes = np.array([np.count_nonzero(m) for m in (*masks,reference)])
        if (np.any(sizes[:3]<4) or sizes[3]<10):
            return
        # RGB and DVS projections have different focal lengths. This small
        # translation is display only; the next OV anchor replaces it.
        rgb = [p+shift[i]*.45 for i,p in enumerate(self.rgb_anchor_regions)]
        areas = sizes*(36*.02)
        indices = [np.nonzero(m) for m in (*masks,reference)]
        self.rois = (now,rgb,polygons,masks,reference,True,areas,indices)
        self.last_roi_shift[:] = shift
