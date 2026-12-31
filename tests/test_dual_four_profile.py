"""Offline dual-lane admission and custody; never use live cgroups or Docker."""
from copy import deepcopy
import fcntl
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_parallel_verify import engine


def row_for(api, lane="dot", requested=4, count=0, *, generation=None, queued=1):
    generation = generation or ("a" if lane == "dot" else "b") * 32
    lease = ("d" if lane == "dot" else "e") * 32
    profile = api["DUAL_PROFILES"][lane]
    maximum = api["DUAL_APP_MEMORY"][requested]
    ports = api["DUAL_PORTS"][profile]
    return dict(generation=generation, owner=["boot", 19 if lane == "dot" else 20, "123"],
                checkout="/synthetic/" + lane, queued=queued, profile=profile, lane=lane,
                lane_lease=lease, requested_workers=requested, seed=17, deep=False, schedulers=2,
                source={"head": "c"*40, "tree": "f"*40},
                state="running" if count else "waiting", cleanup="pending",
                scope=dict(relative=f"/user.slice/user-{os.getuid()}.slice/dual/{api['dual_scope_name'](lane,lease)}",
                           device=1, inode=2 if lane == "dot" else 3, memory_max=maximum,
                           memory_high=maximum-api["MIB"]*512, cpu_milli=api["DUAL_APP_CPUS"][requested]*1000,
                           swap_max=0),
                allocations=[dict(port=port, name=f"dc-verify-{generation}-{port}",
                                  identity=f"{index+1:032x}", id=None, creation="not-submitted")
                             for index, port in enumerate(ports[:count])],
                admission=frame(api))


def frame(api, available=25, cpus=24, credit=0):
    return dict(available=available*api["GIB"], anon_credit=credit*api["GIB"], cpus=cpus,
                affinity=list(range(cpus)), cpu_limits=[], load=2.0, disk_free=20*api["GIB"],
                swap_out=0, observed_at=10.0,
                io={name:["some avg10=0.00","full avg10=0.00"] for name in ("memory","io")})


class DualProfileTests(TestCase):
    def test_pools_are_distinct_and_strictly_ordered(self):
        api=engine()
        self.assertEqual(api["DUAL_PORTS"], {
            "dual-four-dot": (55800,55801,55802,55803),
            "dual-four-shared": (55810,55811,55812,55813)})
        self.assertFalse(set(api["DUAL_PORTS"]["dual-four-dot"]) & set(api["DUAL_PORTS"]["dual-four-shared"]))
        for lane, pool in api["DUAL_PORTS"].items():
            self.assertFalse(set(pool) & (api["PROTECTED_PORTS"]|set(api["PORTS"])|set(api["EIGHT_PORTS"])))
        self.assertTrue({55820,55821}.issubset(api["PROTECTED_PORTS"]))
        for lane in ("dot","shared"):
            for requested,count in ((2,0),(2,2),(4,0),(4,2),(4,4)):
                good=row_for(api,lane,requested,count)
                api["validate_exact_allocations"](good)
                if count:
                    for port in (5432,55438,55820,55821,55810 if lane=="dot" else 55800):
                        bad=deepcopy(good)
                        bad["allocations"][0].update(port=port,name=f"dc-verify-{bad['generation']}-{port}")
                        with self.subTest(lane=lane,port=port),self.assertRaises(ValueError):
                            api["validate_exact_allocations"](bad)
                else:
                    with self.assertRaises(ValueError):
                        api["validate_exact_allocations"](dict(good,state="admitted"))
        for requested,count in ((2,4),(4,1),(4,3)):
            with self.assertRaises(ValueError):
                api["validate_exact_allocations"](row_for(api,"dot",requested,count))

    def test_cgroup_shape_cannot_change_envelopes(self):
        api=engine(); good=row_for(api)
        for key,value in (("memory_max",10*api["GIB"]),("swap_max",1),("cpu_milli",9000),
                          ("relative","/other/scope"),("inode",0),("memory_high",True)):
            bad=deepcopy(good);bad["scope"][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                api["validate_dual_binding"](bad)

    def test_aggregate_capacity_charges_whole_app_even_for_fallback(self):
        api=engine(); gib=api["GIB"]
        dot=row_for(api,"dot",4);shared=row_for(api,"shared",4,4)
        self.assertEqual(api["dual_required_capacity"]([dot,shared],4),(23*gib,23200))
        self.assertEqual(api["dual_required_capacity"]([dot,shared],2),(22*gib,22400))
        self.assertTrue(api["dual_capacity"](frame(api,23),[dot,shared],4))
        self.assertFalse(api["dual_capacity"](frame(api,22,23),[dot,shared],4))
        self.assertTrue(api["dual_capacity"](frame(api,22,23),[dot,shared],2))
        self.assertTrue(api["dual_capacity"](frame(api,20,24,credit=3),[dot,shared],4))
        self.assertFalse(api["dual_capacity"](frame(api,7,24,credit=18),[dot,shared],4))
        two=row_for(api,"dot",2);peer=row_for(api,"shared",2,2)
        self.assertEqual(api["dual_required_capacity"]([two,peer],2),(18*gib,13600))
        self.assertTrue(api["dual_capacity"](frame(api,18,14),[two,peer],2))
        self.assertFalse(api["dual_capacity"](frame(api,18,13),[two,peer],2))

    def test_known_peer_uses_smaller_bracket_and_actual_affinity(self):
        api=engine(); dot=row_for(api); peer=row_for(api,"shared",4,4)
        gib=api["GIB"]
        observations=[dict(scope=dot["scope"],anon=2*gib),dict(scope=peer["scope"],anon=3*gib),
                      dict(scope=dot["scope"],anon=1*gib),dict(scope=peer["scope"],anon=4*gib)]
        host=[frame(api,21),frame(api,20)]
        with (patch.dict(api,{"dual_owner_scope":Mock(side_effect=observations),
                              "sample":Mock(side_effect=host),
                              "dual_parent_capacity":Mock(side_effect=[(18*gib,None,[]),(19*gib,None,[])])}),
              patch.object(api["os"],"sched_getaffinity",return_value=set(range(24)))):
            result=api["dual_host_frame"](Path("/synthetic"),dot,[peer])
        self.assertEqual(result["available"],18*gib)
        self.assertEqual(result["anon_credit"],4*gib)
        with (patch.dict(api,{"dual_owner_scope":Mock(side_effect=observations),
                              "sample":Mock(side_effect=host),
                              "dual_parent_capacity":Mock(side_effect=[(None,None,[]),(None,None,[])])}),
              patch.object(api["os"],"sched_getaffinity",
                           side_effect=lambda pid:set(range(20)) if pid==peer["owner"][1] else set(range(24))),
              self.assertRaisesRegex(ValueError,"owner affinity changed")):
            api["dual_host_frame"](Path("/synthetic"),dot,[peer])

    def test_actual_scope_is_read_from_temporary_kernel_model(self):
        api=engine(); row=row_for(api); scope=row["scope"]
        with TemporaryDirectory() as directory:
            root=Path(directory)/"cgroup";root.mkdir()
            proc=Path(directory)/"proc";(proc/str(row["owner"][1])).mkdir(parents=True)
            (root/"cgroup.controllers").write_text("memory cpu")
            leaf=root/scope["relative"].lstrip("/");leaf.mkdir(parents=True)
            scope.update(device=leaf.stat().st_dev,inode=leaf.stat().st_ino)
            (proc/str(row["owner"][1])/"cgroup").write_text("0::"+scope["relative"]+"\n")
            inputs={"cpu.max":"800000 100000","memory.max":str(scope["memory_max"]),
                    "memory.high":str(scope["memory_high"]),"memory.swap.max":"0",
                    "memory.current":"100000","memory.stat":"anon 80000\n",
                    "memory.swap.current":"0","memory.events":"oom 0\noom_kill 0\n"}
            for name,value in inputs.items():(leaf/name).write_text(value)
            with patch.dict(api,{"process_identity":lambda *_:row["owner"]}):
                self.assertEqual(api["dual_owner_scope"](row,proc=proc,root=root)["anon"],80000)
                (leaf/"memory.swap.current").write_text("4096")
                with self.assertRaisesRegex(ValueError,"kernel limits"):
                    api["dual_owner_scope"](row,proc=proc,root=root)
                (leaf/"memory.swap.current").write_text("0")
                (leaf/"cpu.max").write_text("900000 100000")
                with self.assertRaisesRegex(ValueError,"scope or budget differs"):
                    api["dual_owner_scope"](row,proc=proc,root=root)

    def test_peer_and_fifo_rules_prevent_mixed_or_overlapping_work(self):
        api=engine();dot=row_for(api);peer=row_for(api,"shared",4,4,queued=0)
        with patch.dict(api,{"owner_alive":lambda row:row["owner"][0]=="boot"}):
            self.assertEqual(api["dual_peer_rows"](dot,[dot,peer]),[peer])
            same=row_for(api,"dot",4,2,generation="c"*32)
            for bad in (same,dict(peer,cleanup="quarantined"),dict(peer,owner=["dead",20,"123"]),
                        dict(peer,profile=None),dict(peer,profile=api["EXACT_EIGHT"])):
                self.assertIsNone(api["dual_peer_rows"](dot,[dot,bad]))
            waiting=row_for(api,"shared",4,0,queued=0)
            self.assertFalse(api["dual_turn"](dot,[dot,waiting],[]))
            waiting["queued"]=3
            self.assertTrue(api["dual_turn"](dot,[dot,waiting],[]))

    def test_actual_temp_mutex_covers_marker_and_reservation_and_second_peer(self):
        api=engine();dot=row_for(api);shared=row_for(api,"shared",4,0,queued=2)
        with TemporaryDirectory() as tmp:
            state=Path(tmp)
            for row in (dot,shared):
                run=state/f"run-{row['generation']}";run.mkdir(mode=0o700)
                api["row_state"](run,row,"waiting")
            marker=api["mark_profile_records"]
            def checked_marker(path):
                # Independent descriptor cannot acquire canonical admission
                # while either exact reservation is being assigned.
                with (path/"admission.lock").open("rb") as fd:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                marker(path)
            def sample(state_,row,peers=()):
                if row["lane"]=="shared":
                    self.assertEqual(len(peers),1)
                    self.assertEqual(len(peers[0]["allocations"]),4)
                return frame(api)
            with (patch.dict(api,{"owner_alive":lambda *_:True,"dual_host_frame":sample,
                                  "available_ports":lambda reserved,pool:list(pool),
                                  "mark_profile_records":checked_marker}),
                  patch.object(api["time"],"monotonic",return_value=10.0)):
                for row in (dot,shared):
                    run=state/f"run-{row['generation']}"
                    api["admit_dual"](state,run,row,4,15,frame(api))
                    self.assertEqual(len(api["read_run"](run)["allocations"]),4)
                api["require_profile_marker"](state/api["PROFILE_MARKER"])
            self.assertFalse({a["port"] for a in dot["allocations"]}&{a["port"] for a in shared["allocations"]})

    def test_fallback_and_stale_pressure_are_distinct(self):
        api=engine();row=row_for(api);peer=row_for(api,"shared",4,4)
        with (patch.dict(api,{"owner_alive":lambda *_:True,
                              "dual_host_frame":lambda *_:frame(api,22,24),
                              "available_ports":lambda reserved,pool:list(pool)}),
              patch.object(api["time"],"monotonic",return_value=10.0)):
            ports,_=api["dual_admission_choice"](Path("/synthetic"),row,[row,peer],frame(api))
            self.assertEqual(ports,[55800,55801])
            with self.assertRaisesRegex(ValueError,"expired"):
                api["dual_admission_choice"](Path("/synthetic"),row,[row,peer],
                                             dict(frame(api),observed_at=4.0))

    def test_adapter_all_phases_reject_stale_or_type_coercion(self):
        api=engine(); row=row_for(api,"dot",4,2)
        profile=dict(name=row["profile"],lane=row["lane"],workers=2,requested_workers=4,
                     schedulers=2,ports=[55800,55801],lane_lease=row["lane_lease"])
        binding=dict(source=row["source"],generation=row["generation"],seed=17,deep=False,
                     execution_profile=profile)
        self.assertEqual(api["require_dual_ack"](binding,binding),binding)
        for key,value in (("workers",2.0),("requested_workers",4.0),("ports",[55800.0,55801]),
                          ("lane","shared"),("lane_lease","0"*32),("schedulers",2.0)):
            bad=dict(binding,execution_profile=dict(profile,**{key:value}))
            with self.subTest(key=key),self.assertRaises(ValueError):
                api["require_dual_ack"](bad,binding)
        for key,value in (("deep",0),("generation","0"*32),("seed",18)):
            with self.assertRaises(ValueError):
                api["require_dual_ack"](dict(binding,**{key:value}),binding)

    def test_old_exclusive_install_operation_conflicts_with_both_new_shared_lanes(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            home=Path(tmp);(home/".local/bin").mkdir(parents=True,mode=0o700)
            with api["profile_operation"](home,shared=True), api["profile_operation"](home,shared=True):
                with self.assertRaises(ValueError):
                    with api["profile_operation"](home):
                        self.fail("exclusive install must not overlap dual leases")
            with api["profile_operation"](home):
                with self.assertRaises(ValueError):
                    with api["profile_operation"](home,shared=True):
                        self.fail("dual launch must not overlap install")

    def test_dead_lane_is_never_swept_by_legacy_reconcile(self):
        api=engine(); row=row_for(api,"dot",4,2)
        with TemporaryDirectory() as tmp:
            state=Path(tmp);run=state/f"run-{row['generation']}";run.mkdir(mode=0o700)
            api["row_state"](run,row,"running")
            cleanup=Mock(side_effect=AssertionError("no cleanup allowed"))
            with patch.dict(api,{"owner_alive":lambda *_:False,"cleanup":cleanup,"BOOT":"boot"}):
                self.assertEqual(api["reconcile"](state,None),[row])
                with self.assertRaisesRegex(ValueError,"distinct boot"):
                    api["recover_dual_generation"](state,row["generation"])
            cleanup.assert_not_called()
