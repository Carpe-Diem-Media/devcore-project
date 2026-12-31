"""Offline dual paging policy. No actual host observation, DB, or runner."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_parallel_verify import engine
from tests.test_dual_four_profile import frame, row_for


class DualPagingTests(TestCase):
    def setUp(self):
        self.api=engine()
        self.mib=self.api["MIB"]

    def step(self, prior, at, swap=0, *, available=23, before_at=None, before_swap=None,
             before_end_at=None, after_at=None, pressure=None, prelaunch=True):
        measured=frame(self.api,available,at=at,swap=swap,before_at=before_at,
                       before_end_at=before_end_at,after_at=after_at,before_swap=before_swap,pressure=pressure)
        return self.api["dual_paging_step"](prior,measured,prelaunch=prelaunch)

    def full_window(self,prefix,available=23,*,pressure_prefix=None,start=0.0,prior=None):
        """Synthetic healthy completion, never a claim about a historical missing suffix."""
        now=[start]
        points=list(prefix)+[prefix[-1]]*(25-len(prefix))
        index=[0]
        def observed(*_):
            ix=index[0];point=points[ix];index[0]+=1
            pressure=pressure_prefix[ix] if pressure_prefix and ix<len(pressure_prefix) else [0,0]
            measurement=frame(self.api,available,at=now[0],swap=point,pressure=[pressure,pressure])
            measurement["io"]={name:["some avg10=0.00",f"full avg10={value}"]
                                for name,value in zip(("memory","io"),pressure)}
            return measurement
        with TemporaryDirectory() as tmp:
            path=Path(tmp);row=row_for(self.api,"dot",2)
            if prior is not None:row["consumer_swap_witness"]=prior
            with (patch.dict(self.api,{"dual_host_frame":observed}),
                  patch.object(self.api["time"],"monotonic",side_effect=lambda:now[0]),
                  patch.object(self.api["time"],"sleep",side_effect=lambda seconds:now.__setitem__(0,now[0]+seconds))):
                result=self.api["dual_preflight"](path,path,row)
            proof=self.api["read"](path/"exact-profile-preflight.json")
            self.assertEqual(len(proof["samples"]),25)
            self.assertEqual(proof["samples"][-1]["observed_at"],start+120)
            self.assertEqual(proof["paging"],result["paging"])
            return result

    def test_actual_failed_prefixes_only_synthetic_complete_healthy_extensions(self):
        for prefix,minimum,pressure in (([0,0,4030464],24437194752/self.api["GIB"],[[0,0],[0,0],[0,4.41]]),
                                        ([0,0,0,28250112],24558637056/self.api["GIB"],[[0,0]]*4),
                                        ([0,22*self.mib],23,[[0,0]]*2)):
            with self.subTest(prefix=prefix):
                result=self.full_window(prefix,minimum,pressure_prefix=pressure)
                self.assertEqual(result["paging"]["last"]-result["paging"]["origin"],prefix[-1])
                self.assertLessEqual(prefix[-1],min(48*self.mib,result["paging"]["minimum_available"]//500))

    def test_first_bracket_and_fresh_near_launch_use_same_origin(self):
        w=self.step(None,0.2,22*self.mib,before_at=0,before_swap=0)
        self.assertEqual(w["origin"],0)
        for i in range(1,25):
            w=self.step(w,0.2+5*i,22*self.mib)
        w=self.step(w,121,24*self.mib,before_at=120.8,before_swap=22*self.mib)
        self.assertEqual(w["last"],24*self.mib)
        self.assertEqual(w["origin"],0)
        with self.assertRaisesRegex(ValueError,"relative cumulative"):
            self.step(w,122,48*self.mib+1,available=30)
        # A real loss of headroom or bad endpoint pressure is not papered over.
        for kw in (dict(available=14),dict(pressure=[[0,0],[0,5.01]])):
            with self.subTest(kw=kw),self.assertRaisesRegex(ValueError,"healthy high headroom"):
                self.step(w,122,25*self.mib,**kw)

    def test_minimum_cap_recomputed_and_low_headroom_zero_route_preserved(self):
        w=self.step(None,0,available=25)
        cap=min(48*self.mib,25*self.api["GIB"]//500)
        self.assertEqual(self.step(w,5,cap,available=25)["last"],cap)
        with self.assertRaisesRegex(ValueError,"relative cumulative"):
            self.step(w,5,cap+1,available=25)
        w=self.step(w,5,40*self.mib,available=25)
        with self.assertRaisesRegex(ValueError,"relative cumulative"):
            self.step(w,10,40*self.mib,available=15)
        zero=self.step(None,0,available=14)
        self.assertEqual(self.step(zero,5,0,available=14)["last"],0)
        with self.assertRaisesRegex(ValueError,"healthy high headroom"):
            self.step(zero,5,1,available=23)

    def test_sustained_intervals_not_reset_or_double_counted_by_forced_points(self):
        w=self.step(None,0)
        w=self.step(w,5,self.mib)
        w=self.step(w,5.2,self.mib)
        self.assertEqual(w["streak"],1)
        w=self.step(w,10,2*self.mib)
        self.assertEqual(w["streak"],2)
        self.assertEqual(self.step(w,10.1,2*self.mib)["streak"],2)
        with self.assertRaisesRegex(ValueError,"sustained"):
            self.step(w,10.2,2*self.mib+1)
        w=self.step(w,15,2*self.mib)
        self.assertEqual(w["streak"],0)
        self.assertEqual(self.step(w,20,3*self.mib)["streak"],1)

    def test_unknown_positive_gap_and_rollback_never_become_healthy(self):
        w=self.step(None,0)
        with self.assertRaisesRegex(ValueError,"unknown observation gap"):
            self.step(w,7,1)
        w=self.step(w,10,0)
        self.assertEqual(w["streak"],0)
        w=self.step(w,15,2*self.mib)
        with self.assertRaisesRegex(ValueError,"backwards"):
            self.step(w,16,self.mib)
        with self.assertRaisesRegex(ValueError,"backwards"):
            self.step(w,14,2*self.mib)
        with self.assertRaisesRegex(ValueError,"invalid dual paging bracket"):
            self.step(w,16,2*self.mib,before_swap=3*self.mib)

    def test_actual_setup_does_not_reset_hard_budget_or_reject_quiet_lower_headroom(self):
        w=self.step(None,0)
        w=self.step(w,5,22*self.mib)
        w=self.step(w,10,22*self.mib)
        w=self.step(w,15,22*self.mib,available=14,prelaunch=False)
        self.assertEqual(w["origin"],0)
        with self.assertRaisesRegex(ValueError,"setup paging outside"):
            self.step(w,16,23*self.mib,available=23,prelaunch=False)
        w=self.step(w,20,22*self.mib,prelaunch=False)
        w=self.step(w,25,48*self.mib,prelaunch=False)
        self.assertEqual(w["last"],48*self.mib)
        with self.assertRaisesRegex(ValueError,"whole-operation cumulative"):
            self.step(w,26,64*self.mib,prelaunch=False)

    def test_fresh_atomic_point_counts_background_without_resetting_reference(self):
        reference=self.full_window([0,22*self.mib])
        at=[121.0]; row=row_for(self.api,"dot",2)
        with (patch.dict(self.api,{"owner_alive":lambda *_:True,
                                  "dual_host_frame":lambda *_:frame(self.api,23,at=at[0],
                                        before_at=at[0]-.1,swap=24*self.mib,before_swap=22*self.mib),
                                  "available_ports":lambda reserved,pool:list(pool)}),
              patch.object(self.api["time"],"monotonic",side_effect=lambda:at[0])):
            ports,metrics=self.api["dual_admission_choice"](Path("/synthetic"),row,[row],reference)
            self.assertEqual(ports,[55800,55801])
            self.assertEqual(metrics["paging"]["origin"],0)
            self.assertEqual(metrics["paging"]["last"],24*self.mib)
            self.assertEqual(reference["observed_at"],120)
            at[0]=126.0
            with self.assertRaisesRegex(ValueError,"expired"):
                self.api["dual_admission_choice"](Path("/synthetic"),row,[row],reference)

    def test_strong_runtime_uses_original_preflight_baseline(self):
        row=row_for(self.api,"dot",2,2)
        w=self.step(None,0)
        w=self.step(w,5,22*self.mib)
        row["admission"]["paging"]=w
        baseline=frame(self.api,23,at=10,swap=22*self.mib)
        final=frame(self.api,23,at=11,swap=64*self.mib,before_swap=22*self.mib,before_at=10.8)
        for f in (baseline,final):
            f["scope_observation"]={"scope":row["scope"],"oom":0,"oom_kill":0}
        now=[10.]
        with (patch.dict(self.api,{"dual_host_frame":lambda *a,**k:baseline if now[0]==10 else final,
                                  "tagged_processes":lambda *_:[]}),
              patch.object(self.api["time"],"monotonic",side_effect=lambda:now[0])):
            observe,_=self.api["execution_guard"](Path("/synthetic"),row["generation"],100,row)
            now[0]=11.
            with self.assertRaisesRegex(self.api["ExecutionLimit"],"cumulative swap-out"):
                observe(force=True)

    def test_authenticated_outer_origin_is_not_reset_at_engine_preflight(self):
        prior=self.step(None,0)
        prior=self.step(prior,5,22*self.mib)
        result=self.full_window([22*self.mib,24*self.mib],start=10,prior=prior)
        self.assertEqual(result["paging"]["origin"],0)
        self.assertEqual(result["paging"]["last"],24*self.mib)
        with self.assertRaisesRegex(ValueError,"unknown observation gap"):
            self.full_window([23*self.mib,23*self.mib],start=12,prior=prior)
        with self.assertRaisesRegex(ValueError,"backwards"):
            self.full_window([21*self.mib,21*self.mib],start=10,prior=prior)

    def test_exact_host_bracket_retains_both_counter_and_pressure_endpoints(self):
        api=self.api; row=row_for(api,"dot",2)
        scopes=[dict(scope=row["scope"],anon=2*api["GIB"])]*2
        first=frame(api,23,at=.05,after_at=0,swap=0)
        second=frame(api,23,at=.2,after_at=.15,swap=22*self.mib)
        first["io"]["io"][1]="full avg10=4.41"
        with (patch.dict(api,{"dual_owner_scope":Mock(side_effect=scopes),
                              "sample":Mock(side_effect=[first,second]),
                              "dual_parent_capacity":lambda *_:(None,None,[])}),
              patch.object(api["os"],"sched_getaffinity",return_value=set(range(24)))):
            bracket=api["dual_host_frame"](Path("/synthetic"),row)
        self.assertEqual(bracket["swap_before"],0)
        self.assertEqual(bracket["swap_out"],22*self.mib)
        self.assertEqual(bracket["paging_pressure"],[[0,4.41],[0,0]])
        self.assertEqual(api["dual_paging_step"](None,bracket,prelaunch=True)["origin"],0)

    def test_actual_stage_guard_updates_same_witness_before_owned_database(self):
        api=self.api;row=row_for(api,"dot",2,2);row["state"]="preparing"
        w=self.step(None,0);w=self.step(w,5,22*self.mib)
        row["admission"]["paging"]=w
        measured=frame(api,23,at=10,swap=24*self.mib,before_swap=22*self.mib,before_at=9.9)
        holder=[w]
        def paging(current):
            holder[0]=api["dual_paging_step"](holder[0],current,prelaunch=False)
            return holder[0]
        observer=Mock();observer.paging=paging
        with TemporaryDirectory() as tmp:
            p=Path(tmp);evidence=p/"evidence";evidence.mkdir()
            registry={row["generation"]:(p,row)}
            with (patch.dict(api,{"archive_live_registry":lambda *_:registry,
                                 "owner_alive":lambda *_:True,"dual_host_frame":lambda *_:measured}),
                  patch.object(api["time"],"monotonic",side_effect=lambda:measured["observed_at"])):
                api["dual_recheck"](p,evidence,row,"post-describe",observer)
                proof=api["read"](evidence/"exact-profile-post-describe.json")
                self.assertTrue(proof["accepted"])
                self.assertEqual(proof["paging"]["origin"],0)
                self.assertEqual(proof["paging"]["last"],24*self.mib)
                measured["swap_out"]=64*self.mib;measured["observed_at"]=11
                measured["swap_before"]=24*self.mib;measured["paging_before_at"]=10.9
                measured["paging_before_end_at"]=10.9;measured["paging_after_at"]=11
                with self.assertRaisesRegex(ValueError,"whole-operation cumulative"):
                    api["dual_recheck"](p,evidence,row,"before-databases",observer)
                self.assertFalse(api["read"](evidence/"exact-profile-before-databases.json")["accepted"])
        self.assertTrue(all(a["id"] is None and a["creation"]=="not-submitted" for a in row["allocations"]))

    def test_forced_actual_guard_before_any_dual_database_secret_or_create(self):
        api=self.api;row=row_for(api,"dot",2,2);row["state"]="preparing"
        api["bind_focus_inventory"](row,[])
        allocation=row["allocations"][0]
        observe=Mock(side_effect=api["ExecutionLimit"]("unsafe actual paging"))
        with TemporaryDirectory() as tmp:
            p=Path(tmp)
            with self.assertRaisesRegex(api["ExecutionLimit"],"unsafe actual paging"):
                api["create_database"](row,allocation,{},p,{},observe)
            self.assertEqual(list(p.iterdir()),[])
        observe.assert_called_once_with(force=True)
        self.assertEqual(allocation["creation"],"not-submitted")
        self.assertIsNone(allocation["id"])

    def test_old_dual_record_read_only_clean_historical_compatibility_not_live(self):
        api=self.api;row=row_for(api,"dot",2,0)
        row["engine_pin"]["version"]="1.5.0";row.pop("consumer_swap_witness")
        with self.assertRaisesRegex(ValueError,"release pin"):
            api["validate_exact_allocations"](row)
        row.update(state="failed",cleanup="clean")
        api["validate_exact_allocations"](row)

    def test_delayed_actual_counter_read_cannot_understate_positive_gap(self):
        w=self.step(None,.3,before_at=0,before_end_at=.1,after_at=.2)
        self.assertEqual(w["last_at"],.2)
        self.assertEqual(w["last_at_end"],.3)
        # A false end-to-start gap is only 5.6s; the conservative prior
        # earliest to current latest actual read span exceeds six seconds.
        with self.assertRaisesRegex(ValueError,"unknown observation gap"):
            self.step(w,6.5,self.mib,before_at=5.9,before_end_at=6.4,
                      after_at=6.4,before_swap=self.mib)

    def test_failed_atomic_and_execution_baseline_points_retain_actual_observation(self):
        api=self.api;row=row_for(api,"dot",2)
        reference=self.full_window([0,22*self.mib])
        actual=frame(api,23,at=121,swap=50*self.mib,before_at=120.9,before_swap=22*self.mib)
        with TemporaryDirectory() as tmp:
            p=Path(tmp);run=p/f"run-{row['generation']}";run.mkdir(mode=0o700)
            api["row_state"](run,row,"waiting")
            with (patch.dict(api,{"owner_alive":lambda *_:True,"dual_host_frame":lambda *_:actual,
                                  "available_ports":lambda reserved,pool:list(pool)}),
                  patch.object(api["time"],"monotonic",return_value=121.0)):
                with self.assertRaisesRegex(ValueError,"relative cumulative"):
                    api["admit_dual"](p,run,row,2,125,reference)
            point=api["read"](run/"exact-profile-admission-points.json")["points"][0]
            self.assertFalse(point["accepted"])
            self.assertEqual(point["current"]["swap_out"],50*self.mib)
            self.assertEqual(point["paging_before"]["origin"],0)
            self.assertIn("relative cumulative",point["reason"])
            self.assertFalse(row["allocations"])
            admitted=row_for(api,"dot",2,2)
            admitted["admission"]["paging"]=reference["paging"]
            with (patch.dict(api,{"dual_host_frame":lambda *a,**k:actual}),
                  patch.object(api["time"],"monotonic",return_value=121.0),
                  self.assertRaisesRegex(ValueError,"relative cumulative")):
                api["execution_guard"](p,admitted["generation"],100,admitted,
                                        first_point_path=run/"execution-baseline.json")
            point=api["read"](run/"execution-baseline.json")
            self.assertFalse(point["accepted"])
            self.assertEqual(point["current"]["swap_out"],50*self.mib)
            self.assertEqual(point["paging_before"]["origin"],0)
            self.assertIn("relative cumulative",point["reason"])

    def test_actual_nonzero_anchor_read_valid_impossible_partial_overlap_invalid(self):
        w=self.step(None,5.2,before_at=0,before_end_at=.1,after_at=5)
        self.assertEqual(w["interval_at"],w["last_at"])
        self.assertEqual(w["interval_at_end"],w["last_at_end"])
        self.api["validate_dual_paging"](w)
        forged=dict(w,last_at=5.1)
        with self.assertRaisesRegex(ValueError,"invalid bound"):
            self.api["validate_dual_paging"](forged)
