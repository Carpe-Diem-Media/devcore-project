"""Synthetic exact-profile resource and mixed-version contracts.

No application, Docker daemon or live workstation state is accessed.
"""
from copy import deepcopy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_parallel_verify import engine

GEN = "a" * 32
OWNER = ["old-boot", 1, "2"]


def metrics(api):
    gib = api["GIB"]
    return dict(available=19*gib, cpus=18, affinity=list(range(18)), cpu_limits=[["1800000", "100000"]],
                load=2.0, disk_free=15*gib, swap_out=0,
                io={kind: ["some avg10=0.00", "full avg10=0.00"] for kind in ("memory", "io")},
                observed_at=10)


def allocation_rows(api, creation="not-submitted"):
    return [dict(port=port, name=f"dc-verify-{GEN}-{port}", identity=f"{i+1:032x}",
                 id=(f"{i+1:064x}" if creation == "absent" else None), creation=creation)
            for i,port in enumerate(api["EIGHT_PORTS"])]


def record(api, state="waiting", creation="not-submitted", empty=False):
    return dict(generation=GEN, owner=OWNER, checkout="/synthetic", queued=1,
                source={"head": "a"*40, "tree": "b"*40}, profile=api["EXACT_EIGHT"],
                seed=17, deep=True, schedulers=2, state=state, cleanup="clean" if state in ("completed","failed") else "pending",
                allocations=[] if empty else allocation_rows(api, creation),
                admission=metrics(api))


class ExactAdmissionTests(TestCase):
    def test_profile_port_pool_is_explicit_disjoint_and_publisher_refuses_protected(self):
        api = engine()
        self.assertEqual(api["EIGHT_PORTS"], (55680,55681,55682,55683,55684,55685,55686,55687))
        self.assertEqual(tuple(api["PORTS"]), (55434,55435,55436,55437))
        self.assertFalse(set(api["EIGHT_PORTS"]) & (set(api["PORTS"]) | api["PROTECTED_PORTS"]))
        for protected in (5432,55432,55433,55438,4220,4221,4240):
            row=record(api)
            row["allocations"][0].update(port=protected, name=f"dc-verify-{GEN}-{protected}")
            with TemporaryDirectory() as tmp:
                target=Path(tmp)
                with self.assertRaisesRegex(ValueError,"invalid exact profile allocation"):
                    api["row_state"](target,row,"admitted")
                self.assertFalse((target/"state.json").exists())
                with self.assertRaisesRegex(ValueError,"unapproved disposable database port"):
                    api["create_database"](row,row["allocations"][0],{},target,{},lambda:None)
        good=record(api)
        api["validate_exact_allocations"](good)
        for change in ("duplicate_port","duplicate_identity","duplicate_id","short","unknown_profile"):
            row=deepcopy(good)
            if change=="duplicate_port": row["allocations"][1]["port"]=row["allocations"][0]["port"]
            elif change=="duplicate_identity": row["allocations"][1]["identity"]=row["allocations"][0]["identity"]
            elif change=="duplicate_id":
                row["allocations"][0]["id"]=row["allocations"][1]["id"]="f"*64
            elif change=="short":row["allocations"].pop()
            else:row["profile"]="unknown"
            with self.subTest(change=change), self.assertRaises(ValueError):
                api["validate_exact_allocations"](row)

    def test_adapter_must_explicitly_acknowledge_exact_profile_before_cache_setup(self):
        api=engine()
        ordinary={"protocol":1,"cache_inputs":["mix.lock"],"cache_paths":["deps","_build"],
                  "database":"verify_test","role":"verify_test","marker":"verify-disposable"}
        binding={"source":{"head":"a"*40,"tree":"b"*40},"generation":GEN,"seed":17,"deep":True,
                 "execution_profile":{"name":api["EXACT_EIGHT"],"workers":8,"schedulers":2,
                                      "ports":list(api["EIGHT_PORTS"])}}
        with self.assertRaisesRegex(ValueError,"did not acknowledge"):
            api["exact_profile_description"](ordinary,binding)
        self.assertEqual(api["exact_profile_description"]({**ordinary,**binding},binding), ordinary)
        for change in ({"deep":1},{"seed":18},{"generation":"b"*32},
                       {"execution_profile":{**binding["execution_profile"],"workers":8.0}},
                       {"execution_profile":{**binding["execution_profile"],"ports":[55438,*api["EIGHT_PORTS"][1:]]}}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                api["exact_profile_description"]({**ordinary,**binding,**change},binding)
        # The exact profile metadata is not an input to the validated ordinary
        # content cache; the acknowledged settings are byte-identical.
        self.assertEqual(api["digest"](ordinary),api["digest"](api["exact_profile_description"]({**ordinary,**binding},binding)))

    def test_capacity_at_all_conservative_boundaries(self):
        api=engine(); good=metrics(api)
        self.assertTrue(api["exact_eight_capacity"](good))
        for patch_values in (dict(available=19*api["GIB"]-1),dict(cpus=17),dict(load=2.01),
                             dict(disk_free=15*api["GIB"]-1),
                             dict(io={"memory":["some avg10=1.01","full avg10=1.01"],
                                      "io":["some avg10=0","full avg10=0"]})):
            self.assertFalse(api["exact_eight_capacity"](dict(good,**patch_values)))
        with self.assertRaisesRegex(ValueError,"pressure telemetry"):
            api["exact_eight_capacity"](dict(good,io={}))
        self.assertEqual(api["worker_count"](4,4,4,4),4)
        self.assertEqual(api["worker_count"](4,3,4,4),2)

    def test_cgroup_ancestor_quota_and_memory_high(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            root=Path(tmp); proc=root/"proc"; (proc/"self").mkdir(parents=True)
            mount=root/"cg"; leaf=mount/"parent/child";leaf.mkdir(parents=True)
            (proc/"self/cgroup").write_text("0::/parent/child\n")
            (proc/"self/mountinfo").write_text(f"12 11 0:12 / {mount} rw - cgroup2 cgroup rw\n")
            (leaf/"memory.max").write_text("4096\n");(leaf/"memory.current").write_text("1024\n")
            (leaf.parent/"memory.high").write_text("3072\n");(leaf.parent/"memory.current").write_text("2048\n")
            (leaf/"cpu.max").write_text("1800000 100000\n");(leaf.parent/"cpu.max").write_text("1600000 100000\n")
            self.assertEqual(api["exact_cgroup_limits"](proc),(1024,16,[["1800000","100000"],["1600000","100000"]]))

    def test_preflight_full_window_and_retains_rejected_observation(self):
        api=engine(); clock=[0.]
        def sleep(delay): clock[0]+=delay
        def measure(_):return metrics(api)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with (patch.dict(api,{"exact_sample":measure}),
                  patch.object(api["time"],"monotonic",side_effect=lambda:clock[0]),
                  patch.object(api["time"],"sleep",side_effect=sleep)):
                result=api["exact_eight_preflight"](root,root)
            self.assertEqual(result["observed_at"],120)
            self.assertEqual(len(api["read"](root/"exact-profile-preflight.json")["samples"]),25)
            samples=Mock(side_effect=[metrics(api),dict(metrics(api),swap_out=4096)])
            with (patch.dict(api,{"exact_sample":samples}),
                  patch.object(api["time"],"sleep"),
                  self.assertRaisesRegex(ValueError,"swap-out")):
                api["exact_eight_preflight"](root,root)
            self.assertEqual(len(api["read"](root/"exact-profile-preflight.json")["samples"]),2)

    def test_exact_reserved_without_fallback_and_rollback_barrier_precedes_publication(self):
        api=engine(); good=metrics(api)
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run=state/f"run-{GEN}";run.mkdir(mode=0o700)
            row=record(api,empty=True)
            for ports,other in [
                (list(api["EIGHT_PORTS"])[:-1],[]),
                (list(api["EIGHT_PORTS"]),[dict(record(api,empty=True),generation="b"*32,cleanup="quarantined",state="incomplete")]),
                (list(api["EIGHT_PORTS"]),[dict(record(api),generation="c"*32,profile=None,state="running")])]:
                with (patch.dict(api,{"reconcile":lambda *_:[row,*other],"exact_sample":lambda *_:good,
                                      "available_ports":lambda *_:ports}),
                      patch.object(api["time"],"monotonic",return_value=10),
                      self.assertRaisesRegex(ValueError,"resource admission timed out")):
                    api["admit"](state,run,row,8,10,pressure=good)
                self.assertEqual(row["allocations"],[])
                self.assertFalse((state/api["PROFILE_MARKER"]).exists())
            with (patch.dict(api,{"reconcile":lambda *_:[row],"exact_sample":lambda *_:good,
                                  "available_ports":lambda *_:list(api["EIGHT_PORTS"]),
                                  "mark_profile_records":Mock(side_effect=OSError("marker failure"))}),
                  patch.object(api["time"],"monotonic",return_value=10),self.assertRaises(OSError)):
                api["admit"](state,run,row,8,10,pressure=good)
            self.assertEqual(row["allocations"],[])
            with (patch.dict(api,{"reconcile":lambda *_:[row],"exact_sample":lambda *_:good,
                                  "available_ports":lambda *_:list(api["EIGHT_PORTS"])}),
                  patch.object(api["time"],"monotonic",return_value=10)):
                api["admit"](state,run,row,8,10,pressure=good)
            self.assertEqual(tuple(a["port"] for a in row["allocations"]),api["EIGHT_PORTS"])
            self.assertEqual(api["read_run"](run)["state"],"admitted")
            api["require_profile_marker"](state/api["PROFILE_MARKER"])
            # A legacy v1.3.1 registry reader rejects this nonlegacy port even
            # after cleanup. The actual legacy parser is also exercised in private review.
            self.assertTrue(any(a["port"] not in api["PORTS"] for a in row["allocations"]))

    def test_legacy_waiter_cannot_coexist_with_exact_owner_or_quarantine(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run=state/"run-normal";run.mkdir()
            normal={"generation":"b"*32,"state":"waiting","queued":3,"allocations":[],"checkout":"/other"}
            for exact in (record(api,state="running"),dict(record(api,empty=True),state="incomplete",cleanup="quarantined")):
                with (patch.dict(api,{"reconcile":lambda *_:[normal,exact],"sample":lambda *_:metrics(api),
                                      "available_ports":lambda *_:list(api["PORTS"])}),
                      patch.object(api["time"],"monotonic",return_value=10),
                      self.assertRaisesRegex(ValueError,"resource admission timed out")):
                    api["admit"](state,run,normal,4,10)
                self.assertEqual(normal["allocations"],[])

    def test_before_each_setup_stage_recheck_uses_exact_floor_and_actual_quota(self):
        api=engine(); row=record(api,state="preparing"); admitted=row["admission"]
        for phase in ("before-execution","post-describe","before-databases"):
            with TemporaryDirectory() as tmp:
                evidence=Path(tmp)
                for current in (dict(admitted,available=19*api["GIB"]-1),
                                dict(admitted,cpu_limits=[["1800001","100000"]])):
                    with (patch.dict(api,{"exact_sample":lambda *_:current}),
                          self.assertRaises(ValueError)):
                        api["exact_eight_recheck"](evidence,evidence,row,phase)
                    self.assertFalse(api["read"](evidence/f"exact-profile-{phase}.json")["accepted"])
                with patch.dict(api,{"exact_sample":lambda *_:admitted}):
                    api["exact_eight_recheck"](evidence,evidence,row,phase)
                self.assertTrue(api["read"](evidence/f"exact-profile-{phase}.json")["accepted"])

    def test_runtime_guard_retains_hard_failure_and_does_not_count_rapid_force_as_streak(self):
        api=engine(); good=metrics(api); row=record(api,state="running")
        for bad in (dict(good,available=8*api["GIB"]-1),dict(good,swap_out=64*api["MIB"]),
                    dict(good,cpu_limits=[["1800001","100000"]])):
            sampler=Mock(side_effect=[good,bad])
            with (patch.dict(api,{"exact_sample":sampler,"tagged_processes":lambda *_:[]}),
                  self.assertRaises(api["ExecutionLimit"])):
                observe,retained=api["execution_guard"](Path("/synthetic"),GEN,100,row)
                observe(force=True)
            self.assertEqual(len(retained["samples"]),1)
        low=dict(good,available=9*api["GIB"])
        clock=[0.]
        with (patch.dict(api,{"exact_sample":Mock(side_effect=[good]+[low]*5),"tagged_processes":lambda *_:[]}),
              patch.object(api["time"],"monotonic",side_effect=lambda:clock[0])):
            observe,_=api["execution_guard"](Path("/synthetic"),GEN,100,row)
            observe(force=True);observe(force=True);observe(force=True)
            clock[0]=1
            observe()
            clock[0]=2
            with self.assertRaises(api["ExecutionLimit"]):observe()


class ExactRuntimeSwapTests(TestCase):
    """Counterfactual resource sequences; no actual paging or DB allocation."""

    def setUp(self):
        self.api=engine()
        self.good=metrics(self.api)
        self.gib=self.api["GIB"]
        self.mib=self.api["MIB"]
        self.page=4096

    def pressure(self, memory=0, io=0):
        return {kind: ["some avg10=0.00", f"full avg10={value}"]
                for kind, value in (("memory", memory), ("io", io))}

    def tick(self, elapsed, pages, *, force=False, **changes):
        return elapsed, force, dict(swap_out=pages*self.page, **changes)

    def trace(self, sequence, *, baseline=None, failure=None, exact=True):
        clock=[0.]
        initial=dict(self.good, **(baseline or {}))
        samples=Mock(side_effect=[initial]+[dict(self.good, **changes) for _,_,changes in sequence])
        row=record(self.api, state="running") if exact else None
        key="exact_sample" if exact else "sample"
        with (patch.dict(self.api,{key:samples,"tagged_processes":lambda *_:[]}),
              patch.object(self.api["time"],"monotonic",side_effect=lambda:clock[0])):
            observe, evidence=self.api["execution_guard"](Path("/synthetic"),GEN,100,row)
            for i,(elapsed,force,_changes) in enumerate(sequence):
                clock[0]=elapsed
                if failure and i==len(sequence)-1:
                    with self.assertRaisesRegex(self.api["ExecutionLimit"], failure):
                        observe(force=force)
                else:
                    observe(force=force)
            self.assertEqual(len(evidence["samples"]),len(sequence))
        self.assertEqual(samples.call_count,len(sequence)+1)

    def test_high_headroom_streak_is_allowed_at_existing_boundaries_until_hard_cap(self):
        safe=self.pressure(memory=1, io=5)
        seq=[self.tick(i,p,io=safe) for i,p in enumerate([1,2,3,100,400,64*256-1])]
        self.trace(seq)
        self.trace(seq+[self.tick(6,64*256,io=safe)],failure="cumulative swap-out limit")

    def test_any_risk_in_positive_interval_streak_revokes_early_exemption(self):
        for risky in (dict(available=19*self.gib-1),dict(io=self.pressure(memory=1.01)),
                      dict(io=self.pressure(io=5.01))):
            for position in range(3):
                with self.subTest(risk=risky,position=position):
                    seq=[self.tick(i,i+1,**(risky if i==position else {})) for i in range(3)]
                    self.trace(seq,failure="unsafe sustained swap-out")
        self.trace([self.tick(i,i+1) for i in range(3)],
                   baseline=dict(available=19*self.gib-1),failure="unsafe sustained swap-out")

    def test_forced_observations_before_first_or_inside_streak_cannot_be_erased(self):
        low=dict(available=19*self.gib-1)
        # A forced observation before the first positive interval counts, even
        # when its own swap counter has not advanced, and later high samples
        # do not restore the exemption.
        self.trace([self.tick(0,0),self.tick(.2,0,force=True,**low),
                    self.tick(1,1),self.tick(2,2),self.tick(3,3)],failure="unsafe sustained swap-out")
        self.trace([self.tick(0,1),self.tick(.2,1,force=True,**low),
                    self.tick(.4,1,force=True),self.tick(1,2),self.tick(2,3)],failure="unsafe sustained swap-out")
        # Forced checkpoints never count as extra periodic intervals.
        self.trace([self.tick(0,1,**low),self.tick(.2,2,force=True),
                    self.tick(.4,3,force=True),self.tick(1,4),self.tick(2,5)],failure="unsafe sustained swap-out")
        # A risk observed after a third safe interval revokes exemption now,
        # even with no additional periodic tick or newly swapped page.
        self.trace([self.tick(0,1),self.tick(1,2),self.tick(2,3),
                    self.tick(2.2,3,force=True,**low)],failure="unsafe sustained swap-out")

    def test_true_unchanged_interval_resets_streak_but_risky_endpoint_is_preserved(self):
        prefix=[self.tick(0,1,available=19*self.gib-1),self.tick(1,2)]
        next_three=[self.tick(3,3),self.tick(4,4),self.tick(5,5)]
        self.trace(prefix+[self.tick(2,2)]+next_three)
        self.trace(prefix+[self.tick(2,2,available=19*self.gib-1)]+next_three,
                   failure="unsafe sustained swap-out")
        # A backward counter is not a genuine unchanged interval.
        self.trace([self.tick(0,2),self.tick(1,1)],failure="swap-out counter decreased")
        self.trace([self.tick(0,2),self.tick(.2,1,force=True)],failure="swap-out counter decreased")

    def test_other_exact_runtime_limits_and_unreadable_pressure_still_fail(self):
        self.trace([self.tick(0,0,available=8*self.gib)])
        self.trace([self.tick(0,0,available=8*self.gib-1)],failure="hard memory reserve")
        self.trace([self.tick(i,0,available=10*self.gib-1) for i in range(3)],failure="sustained low memory")
        self.trace([self.tick(i,0,available=10*self.gib) for i in range(3)])
        self.trace([self.tick(i,0,io=self.pressure(memory=1.01)) for i in range(3)],failure="sustained full pressure")
        self.trace([self.tick(i,0,io=self.pressure(io=5.01)) for i in range(3)],failure="sustained full pressure")
        self.trace([self.tick(0,0,disk_free=5*self.gib)])
        self.trace([self.tick(0,0,disk_free=5*self.gib-1)],failure="runtime disk floor")
        self.trace([self.tick(0,0,cpu_limits=[["1800001","100000"]])],failure="CPU quota or affinity")
        self.trace([self.tick(0,1,io={})],failure="pressure telemetry is unavailable")
        self.trace([self.tick(0,1,io={"memory":[1,2]})],failure="pressure telemetry is unavailable")
        # Both pressure metrics must be read, even if the first is unsafe.
        self.trace([self.tick(0,1,io={"memory":self.pressure(memory=2)["memory"]})],failure="pressure telemetry is unavailable")
        self.trace([self.tick(0,0)],baseline=dict(swap_out=self.page),failure="cumulative swap-out limit")

    def test_invalid_baseline_or_cancelled_or_timed_out_run_cannot_benefit(self):
        with (patch.dict(self.api,{"exact_sample":Mock(return_value=dict(self.good,io={}))}),
              self.assertRaisesRegex(self.api["ExecutionLimit"], "pressure telemetry is unavailable")):
            self.api["execution_guard"](Path("/synthetic"),GEN,100,record(self.api,state="running"))
        clock=[0.]
        samples=Mock(side_effect=[self.good]+[dict(self.good,swap_out=i*self.page) for i in range(1,4)])
        with (patch.dict(self.api,{"exact_sample":samples,"tagged_processes":lambda *_:[]}),
              patch.object(self.api["time"],"monotonic",side_effect=lambda:clock[0])):
            observe,evidence=self.api["execution_guard"](Path("/synthetic"),GEN,3,record(self.api,state="running"))
            for i in range(3):
                clock[0]=i
                observe()
            with patch.dict(self.api,{"CANCELLED":True}),self.assertRaises(KeyboardInterrupt):
                observe(force=True)
            clock[0]=3
            with self.assertRaisesRegex(self.api["ExecutionLimit"],"timed out"):
                observe(force=True)
            self.assertEqual(len(evidence["samples"]),3)
            self.assertEqual(samples.call_count,4)

    def test_ordinary_profiles_keep_original_memory_and_swap_limits(self):
        # Legacy path has no exact pressure, affinity or streak constraints.
        seq=[self.tick(i,i+1,available=3*self.gib) for i in range(4)]
        self.trace(seq,exact=False)
        self.trace([self.tick(0,self.gib//self.page-1,available=2*self.gib)],exact=False)
        self.trace([self.tick(0,self.gib//self.page,available=2*self.gib)],exact=False,failure="workstation memory or swap threshold")
        self.trace([self.tick(0,0,available=2*self.gib-1)],exact=False,failure="workstation memory or swap threshold")



class ExactArchiveTests(TestCase):
    def fake_absent(self,api):
        return {"owner_alive":lambda *_:False,"tagged_processes":lambda *_:[],
                "docker_inventory":Mock(return_value=[]),"container_info":Mock(return_value=None),
                "owned_containers":Mock(return_value=[]),"available_ports":lambda _,ports: list(ports)}

    def test_archive_preserves_bytes_and_manifest_and_clears_marker_only_when_clean(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run=state/f"run-{GEN}";run.mkdir(mode=0o700)
            row=record(api,state="completed",creation="absent")
            api["save"](run/"state.json",row);api["mark_profile_records"](state)
            evidence=run/"evidence";evidence.mkdir();(evidence/"receipt.json").write_bytes(b"immutable receipt\n")
            old=(run/"state.json").read_bytes()
            with patch.dict(api,self.fake_absent(api)):
                self.assertEqual(api["archive_clean_profiles"](state),1)
            archived=state/api["PROFILE_ARCHIVE"]/run.name
            self.assertFalse(run.exists());self.assertFalse((state/api["PROFILE_MARKER"]).exists())
            self.assertEqual((archived/"state.json").read_bytes(),old)
            self.assertEqual((archived/"evidence/receipt.json").read_bytes(),b"immutable receipt\n")
            manifest=api["read"](archived.parent/(run.name+".manifest.json"))
            self.assertEqual(manifest["files"]["evidence/receipt.json"]["sha256"],
                             hashlib.sha256(b"immutable receipt\n").hexdigest())

    def test_archive_rejects_live_quarantined_uncertain_or_occupied_port_without_moving(self):
        api=engine()
        for mode in ("live","quarantine","uncertain","id-present","port-present"):
            with TemporaryDirectory() as tmp:
                state=Path(tmp);run=state/f"run-{GEN}";run.mkdir(mode=0o700)
                row=record(api,state="completed",creation="absent");fake=self.fake_absent(api)
                if mode=="live":fake["owner_alive"]=lambda *_:True
                elif mode=="quarantine":row["cleanup"]="quarantined";row["state"]="incomplete"
                elif mode=="uncertain":row["allocations"][0].update(creation="uncertain",id=None)
                elif mode=="id-present":fake["container_info"]=Mock(return_value={"Id":row["allocations"][0]["id"]})
                else:fake["available_ports"]=lambda _,ports:[p for p in ports if p!=ports[0]]
                api["save"](run/"state.json",row);api["mark_profile_records"](state)
                with patch.dict(api,fake),self.assertRaises(ValueError):
                    api["archive_clean_profiles"](state)
                self.assertTrue(run.exists());self.assertTrue((state/api["PROFILE_MARKER"]).exists())

    def prepare_interrupted(self, api, state, *, moved):
        run=state/f"run-{GEN}";run.mkdir(mode=0o700)
        row=record(api,state="completed",creation="absent")
        api["save"](run/"state.json",row)
        (run/"receipt.json").write_bytes(b"original receipt")
        api["mark_profile_records"](state)
        dest=state/api["PROFILE_ARCHIVE"];dest.mkdir(mode=0o700)
        manifest=dest/(run.name+".manifest.json")
        api["save"](manifest,api["profile_archive_manifest"](run))
        if moved:
            run.rename(dest/run.name)
        return run,dest,manifest

    def test_interruption_before_rename_revalidates_physical_absence_and_preserves_manifest(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run,dest,manifest=self.prepare_interrupted(api,state,moved=False)
            original=manifest.read_bytes();fake=self.fake_absent(api)
            fake["available_ports"]=lambda _,ports:list(ports[1:])
            with patch.dict(api,fake),self.assertRaisesRegex(ValueError,"not independently absent"):
                api["archive_clean_profiles"](state)
            self.assertTrue(run.exists())
            self.assertEqual(manifest.read_bytes(),original)
            self.assertTrue((state/api["PROFILE_MARKER"]).exists())
            with patch.dict(api,self.fake_absent(api)):
                self.assertEqual(api["archive_clean_profiles"](state),1)
            self.assertEqual(manifest.read_bytes(),original)
            self.assertEqual((dest/run.name/"receipt.json").read_bytes(),b"original receipt")

    def test_interruption_after_rename_revalidates_moved_record_and_original_ids_ports(self):
        api=engine()
        for mode in ("id-present","port-present","owner-live","quarantined"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                state=Path(tmp);run,dest,manifest=self.prepare_interrupted(api,state,moved=True)
                archived=dest/run.name
                fake=self.fake_absent(api)
                if mode=="id-present":fake["container_info"]=Mock(return_value={"Id":"f"*64})
                elif mode=="port-present":fake["available_ports"]=lambda _,ports:list(ports[1:])
                elif mode=="owner-live":fake["owner_alive"]=lambda *_:True
                else:
                    row=api["read"](archived/"state.json")
                    row.update(cleanup="quarantined",state="incomplete")
                    api["save"](archived/"state.json",row)
                    api["save"](manifest,api["profile_archive_manifest"](archived))
                original=manifest.read_bytes()
                with patch.dict(api,fake),self.assertRaises(ValueError):
                    api["archive_clean_profiles"](state)
                self.assertTrue(archived.exists())
                self.assertFalse(run.exists())
                self.assertEqual(manifest.read_bytes(),original)
                self.assertTrue((state/api["PROFILE_MARKER"]).exists())

    def test_new_evidence_of_ownership_after_rename_retains_marker_until_fresh_recheck(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run,dest,manifest=self.prepare_interrupted(api,state,moved=False)
            fake=self.fake_absent(api);fake["container_info"]=Mock(side_effect=[None]*8+[{"Id":"f"*64}])
            with patch.dict(api,fake),self.assertRaisesRegex(ValueError,"not independently absent"):
                api["archive_clean_profiles"](state)
            self.assertFalse(run.exists())
            self.assertTrue((dest/run.name).exists())
            self.assertTrue((state/api["PROFILE_MARKER"]).exists())
            original=manifest.read_bytes()
            with patch.dict(api,self.fake_absent(api)):
                self.assertEqual(api["archive_clean_profiles"](state),0)
            self.assertEqual(manifest.read_bytes(),original)
            self.assertFalse((state/api["PROFILE_MARKER"]).exists())

    def test_orphan_corrupt_duplicate_and_missing_archive_pairs_fail_closed(self):
        api=engine()
        for mode in ("orphan","missing","corrupt","duplicate","unknown"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                state=Path(tmp);run,dest,manifest=self.prepare_interrupted(api,state,moved=True)
                archived=dest/run.name
                if mode=="orphan":
                    # Move the synthetic record out of both registries without
                    # deleting it; its surviving manifest must not be ignored.
                    archived.rename(state/"retained-for-test")
                elif mode=="missing":manifest.unlink()
                elif mode=="corrupt":manifest.write_text("{}")
                elif mode=="duplicate":
                    run.mkdir(mode=0o700)
                    api["save"](run/"state.json",api["read"](archived/"state.json"))
                else:(dest/"unexpected").write_text("unexpected")
                with patch.dict(api,self.fake_absent(api)),self.assertRaises(ValueError):
                    api["archive_clean_profiles"](state)
                self.assertTrue((state/api["PROFILE_MARKER"]).exists())

    def test_unreadable_subtree_does_not_silently_shorten_manifest_or_archive(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run=state/f"run-{GEN}";run.mkdir(mode=0o700)
            api["save"](run/"state.json",record(api,state="completed",creation="absent"))
            api["mark_profile_records"](state)
            def unreadable_walk(*args, **kwargs):
                # Real os.walk calls onerror when scandir fails. A simulated
                # unreadable child must propagate rather than omit its bytes.
                self.assertTrue(callable(kwargs.get("onerror")))
                kwargs["onerror"](PermissionError("synthetic unreadable subtree"))
            with (patch.dict(api,self.fake_absent(api)),
                  patch.object(api["os"],"walk",side_effect=unreadable_walk),
                  self.assertRaises(PermissionError)):
                api["archive_clean_profiles"](state)
            self.assertTrue(run.exists())
            self.assertTrue((state/api["PROFILE_MARKER"]).exists())

    def test_unreadable_live_metadata_before_move_and_after_move_retains_barrier(self):
        api=engine()
        for stage in ("initial","final"):
            with self.subTest(stage=stage), TemporaryDirectory() as tmp:
                state=Path(tmp);run,dest,manifest=self.prepare_interrupted(api,state,moved=False)
                # An unrelated clean legacy generation is still a canonical
                # row; its unreadability must never be treated as nonexistence.
                legacy=state/("run-"+"b"*32);legacy.mkdir(mode=0o700)
                row=record(api,state="completed",creation="absent",empty=True)
                row.update(generation="b"*32,allocations=[])
                row.pop("profile")
                metadata=legacy/"state.json"
                api["save"](metadata,row)
                original_lstat=Path.lstat
                def lstat(path,*args,**kwargs):
                    if path==metadata and (stage=="initial" or (dest/run.name).is_dir()):
                        raise PermissionError("synthetic unreadable live state.json")
                    return original_lstat(path,*args,**kwargs)
                with (patch.dict(api,self.fake_absent(api)),patch.object(Path,"lstat",lstat),
                      self.assertRaises(PermissionError)):
                    api["archive_clean_profiles"](state)
                self.assertTrue((state/api["PROFILE_MARKER"]).exists())
                self.assertTrue(metadata.is_file())
                self.assertEqual(run.exists(),stage=="initial")
                self.assertEqual((dest/run.name).exists(),stage=="final")
                self.assertTrue(manifest.is_file())

    def test_unreadable_archive_directory_is_not_absent_when_marker_remains(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run,dest,_=self.prepare_interrupted(api,state,moved=True)
            original_lstat=Path.lstat
            def lstat(path,*args,**kwargs):
                if path==dest:
                    raise PermissionError("synthetic unreadable archive directory")
                return original_lstat(path,*args,**kwargs)
            with (patch.dict(api,self.fake_absent(api)),patch.object(Path,"lstat",lstat),
                  self.assertRaises(PermissionError)):
                api["archive_clean_profiles"](state)
            self.assertTrue((state/api["PROFILE_MARKER"]).exists())
            self.assertTrue((dest/run.name).exists())

    def test_genuine_empty_owned_prepublication_directory_uses_explicit_enoent(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run,dest,_=self.prepare_interrupted(api,state,moved=False)
            empty=state/("run-"+"b"*32);empty.mkdir(mode=0o700)
            with patch.dict(api,self.fake_absent(api)):
                self.assertEqual(api["archive_clean_profiles"](state),1)
            self.assertTrue(empty.is_dir())
            self.assertFalse((empty/"state.json").exists())
            self.assertFalse((state/api["PROFILE_MARKER"]).exists())
            self.assertTrue((dest/run.name).exists())

    def test_missing_metadata_nonempty_or_unsafe_prepublication_is_not_ignored(self):
        api=engine()
        for mode in ("nonempty","dangling-metadata","symlink-run","unprivate"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                state=Path(tmp);run,dest,_=self.prepare_interrupted(api,state,moved=False)
                other=state/("run-"+"b"*32)
                if mode=="symlink-run":
                    target=state/"other";target.mkdir(mode=0o700);other.symlink_to(target,target_is_directory=True)
                else:
                    other.mkdir(mode=0o755 if mode=="unprivate" else 0o700)
                    other.chmod(0o755 if mode=="unprivate" else 0o700)
                    if mode=="nonempty":(other/"work").mkdir()
                    elif mode=="dangling-metadata":(other/"state.json").symlink_to(other/"missing")
                with patch.dict(api,self.fake_absent(api)),self.assertRaises(ValueError):
                    api["archive_clean_profiles"](state)
                self.assertTrue(run.exists())
                self.assertTrue((state/api["PROFILE_MARKER"]).exists())

    def test_failed_unused_reservation_can_be_archived_only_after_absence(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run=state/f"run-{GEN}";run.mkdir(mode=0o700)
            row=record(api,state="failed")
            api["save"](run/"state.json",row);api["mark_profile_records"](state)
            with patch.dict(api,self.fake_absent(api)):
                self.assertEqual(api["archive_clean_profiles"](state),1)

    def test_exact_late_create_stays_charged_until_exact_owner_cleanup(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            run=Path(tmp);row=record(api,state="incomplete")
            a=row["allocations"][0];a["creation"]="uncertain"
            late={"Id":"f"*64,"Config":{"Labels":{api["LABEL"]:GEN,api["ALLOCATION_LABEL"]:a["identity"]}}}
            remove=Mock()
            with patch.dict(api,{"owned_containers":Mock(return_value=[]),"command":remove}):
                self.assertFalse(api["cleanup"](row,run))
                remove.assert_not_called()
            with patch.dict(api,{"owned_containers":Mock(side_effect=[[late],[]]),
                                 "container_info":Mock(return_value=None),"command":remove}):
                self.assertTrue(api["cleanup"](row,run))
                self.assertEqual(a["id"],"f"*64)
                self.assertEqual(a["creation"],"absent")
                self.assertIn("f"*64,remove.call_args.args[0])
