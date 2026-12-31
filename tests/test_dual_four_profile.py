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
                source={"head": "c"*40, "tree": "f"*40},consumer_mode="7"*32,
                engine_pin={"version":"1.5.2","release":"8"*40,"sha256":"9"*64},
                requested_focus_indices=[],
                consumer_swap_witness=api["dual_paging_step"](None,frame(api,at=0),prelaunch=True),
                state="running" if count else "waiting", cleanup="pending",
                scope=dict(relative=f"/user.slice/user-{os.getuid()}.slice/dual/{api['dual_scope_name'](lane,lease)}",
                           device=1, inode=2 if lane == "dot" else 3, memory_max=maximum,
                           memory_high=maximum-api["MIB"]*512, cpu_milli=api["DUAL_APP_CPUS"][requested]*1000,
                           swap_max=0),
                allocations=[dict(port=port, name=f"dc-verify-{generation}-{port}",
                                  identity=f"{index+1:032x}", id=None, creation="not-submitted")
                             for index, port in enumerate(ports[:count])],
                admission=frame(api))


def frame(api, available=25, cpus=24, credit=0, *, at=10.0, before_at=None,
          before_end_at=None, after_at=None, swap=0, before_swap=None, pressure=None):
    before_at=at if before_at is None else before_at
    before_end_at=before_at if before_end_at is None else before_end_at
    after_at=at if after_at is None else after_at
    return dict(available=int(available*api["GIB"]), anon_credit=credit*api["GIB"], cpus=cpus,
                affinity=list(range(cpus)), cpu_limits=[], load=2.0, disk_free=20*api["GIB"],
                swap_out=swap, swap_before=swap if before_swap is None else before_swap,
                observed_at=at, paging_before_at=before_at, paging_before_end_at=before_end_at,
                paging_after_at=after_at, paging_read_start=after_at,paging_read_end=at,
                paging_pressure=pressure or [[0,0],[0,0]],
                io={name:["some avg10=0.00","full avg10=0.00"] for name in ("memory","io")})


def pressure_reference(api):
    f=frame(api)
    return {**f, "paging":api["dual_paging_step"](None,f,prelaunch=True)}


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
                    api["admit_dual"](state,run,row,4,15,pressure_reference(api))
                    self.assertEqual(len(api["read_run"](run)["allocations"]),4)
                api["require_profile_marker"](state/api["PROFILE_MARKER"])
            self.assertFalse({a["port"] for a in dot["allocations"]}&{a["port"] for a in shared["allocations"]})

    def test_fallback_and_stale_pressure_are_distinct(self):
        api=engine();row=row_for(api);peer=row_for(api,"shared",4,4)
        with (patch.dict(api,{"owner_alive":lambda *_:True,
                              "dual_host_frame":lambda *_:frame(api,22,24),
                              "available_ports":lambda reserved,pool:list(pool)}),
              patch.object(api["time"],"monotonic",return_value=10.0)):
            ports,_=api["dual_admission_choice"](Path("/synthetic"),row,[row,peer],pressure_reference(api))
            self.assertEqual(ports,[55800,55801])
            with self.assertRaisesRegex(ValueError,"expired"):
                api["dual_admission_choice"](Path("/synthetic"),row,[row,peer],
                                             dict(pressure_reference(api),observed_at=4.0,paging_after_at=4.0))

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

    def test_dual_pg_kernel_caps_and_exact_container_identity(self):
        api=engine();row=row_for(api,"dot",2,2)
        allocation=row["allocations"][0]; allocation["id"]="f"*64
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"cgroup";root.mkdir();(root/"cgroup.controllers").write_text("memory cpu")
            proc=Path(tmp)/"proc";(proc/"99").mkdir(parents=True)
            relative=f"/system.slice/docker-{allocation['id']}.scope"
            leaf=root/relative.lstrip("/");leaf.mkdir(parents=True)
            (proc/"99"/"cgroup").write_text("0::"+relative+"\n")
            files={"cpu.max":"40000 100000","memory.max":str(api["DUAL_PG_MEMORY"]),
                   "memory.swap.max":"0","memory.swap.current":"0","memory.events":"oom 0\noom_kill 0\n"}
            for name,value in files.items():(leaf/name).write_text(value)
            info=dict(Id=allocation["id"],Name="/"+allocation["name"],State={"Running":True,"Pid":99},
                      HostConfig={"Memory":api["DUAL_PG_MEMORY"],"MemorySwap":api["DUAL_PG_MEMORY"],
                                  "NanoCpus":400000000})
            with patch.dict(api,{"known_container_process":lambda *_:["boot",99,"123"]}):
                actual=api["dual_pg_scope"](allocation,info,proc=proc,root=root)
                self.assertEqual(actual["relative"],relative)
                allocation["pg_scope"]=actual
                self.assertEqual(api["dual_pg_scope"](allocation,proc=proc,root=root),actual)
                (leaf/"memory.swap.max").write_text("4096")
                with self.assertRaisesRegex(ValueError,"kernel hard caps"):
                    api["dual_pg_scope"](allocation,proc=proc,root=root)
                (leaf/"memory.swap.max").write_text("0")
                (leaf/"memory.events").write_text("oom 1\noom_kill 0")
                with self.assertRaisesRegex(ValueError,"OOM state changed"):
                    api["dual_pg_scope"](allocation,proc=proc,root=root)

    def test_not_submitted_dual_cleanup_still_requires_full_generation_absence(self):
        api=engine();row=row_for(api,"dot",2,2)
        with TemporaryDirectory() as tmp:
            run=Path(tmp);(run/"work").mkdir()
            inspect=Mock(return_value=[])
            with patch.dict(api,{"BOOT":"another-boot","process_identity":lambda *_:None,
                                 "docker_inventory":inspect,"owned_containers":lambda *_:[],
                                 "available_ports":lambda *_:[55800,55801,55802,55803]}):
                self.assertTrue(api["cleanup"](row,run))
                self.assertTrue(any(f"label={api['LABEL']}={row['generation']}"==call.args[0]
                                    for call in inspect.call_args_list))
            (run/"work").mkdir()
            with (patch.dict(api,{"BOOT":"another-boot","process_identity":lambda *_:None,
                                  "docker_inventory":lambda selector,*_:([{}] if selector.startswith("label=") else []),
                                  "owned_containers":lambda *_:[],"available_ports":lambda *_:[55800,55801]}),
                  self.assertRaisesRegex(ValueError,"generation label or port")):
                api["cleanup"](row,run)
            self.assertTrue((run/"work").is_dir())

    def test_dual_name_check_does_not_change_legacy_renamed_container_rule(self):
        api=engine();row=row_for(api,"dot",2,2);allocation=row["allocations"][0]
        allocation["id"]="a"*64
        info=dict(Id=allocation["id"],Name="/renamed",Config={"Labels":{
            api["LABEL"]:row["generation"],api["ALLOCATION_LABEL"]:allocation["identity"]}})
        api["verify_ownership"](info,row["generation"],allocation)
        with self.assertRaisesRegex(ValueError,"name/id/allocation differs"):
            api["verify_ownership"](info,row["generation"],allocation,exact_name=True)

    def test_actual_ordinary_and_dual_consumer_locks_are_not_interchangeable(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/"parallel.lock"
            with api["lock"](path,wait=0,shared=True) as fd:
                api["consumer_held_lock"](path,os.getpid(),fd,"READ")
                with self.assertRaises(ValueError):
                    api["consumer_held_lock"](path,os.getpid(),fd,"WRITE")
            with api["lock"](path,wait=0) as fd:
                api["consumer_held_lock"](path,os.getpid(),fd,"WRITE")
                with self.assertRaises(ValueError):
                    api["consumer_held_lock"](path,os.getpid(),fd,"READ")

    def test_unqualified_consumer_mode_blocks_raw_ordinary_but_does_not_block_legacy(self):
        api=engine()
        with patch.dict(api,{"strict_consumer_json":lambda *_args,**_kw:{"schema":1}}):
            api["reject_ordinary_during_dual_mode"]()
        for phase in ("activating","active","rolling-back"):
            with (patch.dict(api,{"strict_consumer_json":lambda *_args,**_kw:{"schema":2,
                 "kind":"newyou-dual-four-v1","phase":phase}}),self.assertRaises(ValueError)):
                api["reject_ordinary_during_dual_mode"]()

    def test_genuine_dual_lease_requires_exact_digest_source_mode_launch_and_locks(self):
        api=engine();row=row_for(api,"dot",4,0)
        import hashlib
        from types import SimpleNamespace
        with TemporaryDirectory() as tmp:
            home=Path(tmp);root=home/"state";root.mkdir(mode=0o700)
            sub=root/"dual-four-v1";sub.mkdir(mode=0o700)
            common=root/"parallel.lock";common.touch(mode=0o600)
            path=home/".local/bin/devcore-project";path.parent.mkdir(parents=True)
            path.write_bytes(b"synthetic exact executable")
            path.chmod(0o755)
            pin={"version":"1.5.2","release":"a"*40,"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
            mode={"schema":2,"kind":"newyou-dual-four-v1","phase":"active","mode":"a"*32,"pin":pin,
                  "common_identity":[common.stat().st_dev,common.stat().st_ino]}
            owner=["boot",999999,"42"];row["owner"]=["boot",os.getpid(),"27"]
            record=dict(schema=2,mode=mode["mode"],lane=row["lane"],lease=row["lane_lease"],status="active",
                        swap_witness=row["consumer_swap_witness"],
                        checkout=row["checkout"],scope=row["scope"],requested=row["requested_workers"],
                        seed=row["seed"],deep=row["deep"],owner=owner,fds=[3,4],
                        binding={**row["source"],"base":"e"*40,"merge_base":"e"*40},
                        focus=[["python3","-m","unittest","tests.test_x"]],
                        operation=dict(kind="engine",phase="launched",launch=row["owner"],generation=None))
            api["save"](root/"full-lease.json",mode)
            api["save"](sub/"dot.json",record)
            args=SimpleNamespace(seed=row["seed"],deep=row["deep"])
            locks=Mock()
            with (patch.object(api["pwd"],"getpwuid",return_value=SimpleNamespace(pw_dir=str(home))),
                  patch.dict(api,{"consumer_mode_root":lambda:root,
                                  "process_identity":lambda pid:owner if pid==owner[1] else row["owner"],
                                  "parent_identity_matches":lambda *_:True,"consumer_held_lock":locks})):
                self.assertEqual(api["require_dual_consumer"](row,args),{"mode":mode["mode"],"engine_pin":pin,"requested_focus_indices":[],
                    "consumer_swap_witness":row["consumer_swap_witness"]})
                self.assertEqual(locks.call_count,4)
                for old_version in ("1.5.0", "1.5.1"):
                    api["save"](root/"full-lease.json",dict(mode,pin=dict(pin,version=old_version)))
                    with self.assertRaisesRegex(ValueError,"engine pin invalid"):
                        api["require_dual_consumer"](row,args)
                api["save"](root/"full-lease.json",mode)
                for bad in (dict(record,lease="b"*32),dict(record,mode="b"*32),dict(record,schema=1),
                            dict(record,swap_witness=None),dict(record,swap_witness=dict(record["swap_witness"],origin=1)),
                            dict(record,swap_witness=dict(record["swap_witness"],page_size_bytes=1)),
                            dict(record,binding=dict(record["binding"],tree="e"*40)),
                            dict(record,operation=dict(record["operation"],launch=["boot",777,"42"]))):
                    api["save"](sub/"dot.json",bad)
                    with self.assertRaises(ValueError):
                        api["require_dual_consumer"](row,args)
                api["save"](sub/"dot.json",record)
                path.write_bytes(b"different executable")
                with self.assertRaisesRegex(ValueError,"digest"):
                    api["require_dual_consumer"](row,args)

    def test_complete_sampling_cadence_is_not_a_catchup_burst(self):
        api=engine();row=row_for(api,"dot",2)
        with TemporaryDirectory() as tmp:
            now=[0.0];counter=[0]
            def sample(*_):
                counter[0]+=1
                return frame(api,25,at=now[0])
            with (patch.dict(api,{"dual_host_frame":sample}),
                  patch.object(api["time"],"monotonic",side_effect=lambda:now[0]),
                  patch.object(api["time"],"sleep",side_effect=lambda seconds:now.__setitem__(0,now[0]+seconds))):
                final=api["dual_preflight"](Path(tmp),Path(tmp),row)
                self.assertEqual(counter[0],25);self.assertEqual(final["observed_at"],120)
            now[0]=0;counter[0]=0
            def delayed(*_):
                counter[0]+=1
                if counter[0]==3:now[0]+=8
                return frame(api,25,at=now[0])
            with (patch.dict(api,{"dual_host_frame":delayed}),
                  patch.object(api["time"],"monotonic",side_effect=lambda:now[0]),
                  patch.object(api["time"],"sleep",side_effect=lambda seconds:now.__setitem__(0,now[0]+seconds)),
                  self.assertRaisesRegex(ValueError,"cadence was interrupted")):
                api["dual_preflight"](Path(tmp),Path(tmp),row)

    def test_dual_archive_always_holds_original_common_inode_when_root_exists(self):
        api=engine()
        with TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/"parallel.lock"
            with patch.dict(api,{"consumer_mode_root":lambda:root}):
                # No initial mode still requires real original EX.
                with api["dual_archive_exclusion"]() as held:
                    self.assertTrue(held)
                    with self.assertRaises(ValueError):
                        with api["lock"](path,wait=0,shared=True):
                            self.fail("archive must exclude shared outer reservation")
                api["save"](root/"full-lease.json",{"schema":1})
                with api["dual_archive_exclusion"]() as held:
                    self.assertTrue(held)
            with patch.dict(api,{"consumer_mode_root":lambda:root/"absent"}):
                with api["dual_archive_exclusion"]() as held:
                    self.assertFalse(held)

    def test_dual_pg_absence_requires_actual_old_scope_and_pid_birth_absence(self):
        api=engine();row=row_for(api,"dot",2,2);allocation=row["allocations"][0]
        allocation["id"]="a"*64
        with TemporaryDirectory() as tmp:
            root=Path(tmp)/"cgroup";root.mkdir();(root/"cgroup.controllers").write_text("memory cpu")
            proc=Path(tmp)/"proc";(proc/"99").mkdir(parents=True)
            relative="/system.slice/docker-"+allocation["id"]+".scope"
            leaf=root/relative.lstrip("/");leaf.mkdir(parents=True)
            allocation["pg_scope"]=dict(owner=[api["BOOT"],99,"123"],relative=relative,
                                         device=leaf.stat().st_dev,inode=leaf.stat().st_ino,oom=0,oom_kill=0)
            (leaf/"cgroup.events").write_text("populated 1")
            with self.assertRaisesRegex(ValueError,"scope still populated"):
                api["require_dual_pg_absence"](allocation,proc=proc,root=root)
            (leaf/"cgroup.events").write_text("populated 0")
            (proc/"99"/"stat").write_text("99 (postgres) "+" ".join(["S"]+["0"]*18+["123"]))
            with self.assertRaisesRegex(ValueError,"exact process still present"):
                api["require_dual_pg_absence"](allocation,proc=proc,root=root)
            (proc/"99"/"stat").write_text("99 (postgres) "+" ".join(["S"]+["0"]*18+["124"]))
            api["require_dual_pg_absence"](allocation,proc=proc,root=root)

    def test_unknown_start_after_accepted_create_cannot_claim_same_boot_cleanup(self):
        api=engine();row=row_for(api,"dot",2,2);allocation=row["allocations"][0]
        allocation["start_intent"]=True
        with self.assertRaisesRegex(ValueError,"start intent lacks exact kernel drain"):
            api["require_dual_pg_absence"](allocation,owner_boot=api["BOOT"])
        api["require_dual_pg_absence"](allocation,owner_boot="earlier-boot")
        allocation["start_intent"]=False
        api["require_dual_pg_absence"](allocation,owner_boot=api["BOOT"])

    def test_distinct_reused_focus_port_does_not_allow_canonical_creation_until_all_clean(self):
        api=engine();row=row_for(api,"dot",4,2)
        row["state"]="preparing"
        row["requested_focus_indices"]=[0,3]
        api["bind_focus_inventory"](row,[0,3])
        first,second=row["focus_allocations"]
        self.assertEqual(first["port"],second["port"])
        self.assertEqual(first["port"],row["allocations"][0]["port"])
        self.assertEqual(len({a["identity"] for a in api["registered_allocations"](row)}),4)
        self.assertEqual(len({a["name"] for a in api["registered_allocations"](row)}),4)
        with TemporaryDirectory() as tmp,patch.dict(api,{"command":Mock(side_effect=AssertionError("no Docker"))}):
            with self.assertRaisesRegex(ValueError,"canonical allocation cannot precede"):
                api["create_database"](row,row["allocations"][0],{},Path(tmp),{},lambda:None)
            with self.assertRaisesRegex(ValueError,"previous focus clean"):
                api["create_database"](row,second,{},Path(tmp),{},lambda:None)

    def test_focus_each_has_fresh_checkout_and_exact_cleanup_before_next(self):
        api=engine();row=row_for(api,"dot",4,2);row["state"]="preparing"
        row["requested_focus_indices"]=[0,3]
        api["bind_focus_inventory"](row,[0,3])
        events=[]
        with TemporaryDirectory() as tmp:
            root=Path(tmp);work=root/"work";work.mkdir();inputs=work/"inputs";inputs.mkdir()
            evidence=root/"evidence";evidence.mkdir()
            def phase(name,request,db=None,**options):
                if name=="capacity":
                    events.append(("capacity",request["stage"]))
                    return {"status":"accepted"}
                index=request["focus_index"]; allocation=row["focus_allocations"][[0,3].index(index)]
                self.assertEqual(request["allocation"],allocation["identity"])
                self.assertEqual(options["work"].name,f"focus-{index}")
                result={"status":"passed","focus_index":index,"allocation":allocation["identity"]}
                target=evidence/f"focus-{index}";target.mkdir()
                api["save"](target/"output.json",result)
                events.append(("focus",index))
                return result
            def create(current,allocation,*_):
                index=allocation["focus_index"]
                self.assertTrue(all(a["id"] is None and a["creation"]=="not-submitted" for a in row["allocations"]))
                if index==3:self.assertTrue(row["focus_allocations"][0]["focus_clean"])
                allocation["id"]=f"{index+10:064x}"
                allocation["creation"]="verified"
                allocation["pg_scope"]={}
                events.append(("create",index))
                return {"DB":"mock"}
            def cleanup(current,allocation,*_):
                allocation["creation"]="absent"
                events.append(("cleanup",allocation["focus_index"]))
                return True
            def absence(current,allocation,*_):
                self.assertEqual(allocation["creation"],"absent")
                events.append(("absence",allocation["focus_index"]))
            with patch.dict(api,{"dual_recheck":lambda *_:None,
                                 "checkout":lambda origin,target,*_:target.mkdir(),
                                 "copy_cache":lambda *_args,**_kw:None,
                                 "create_database":create,"cleanup_allocation":cleanup,
                                 "prove_dual_allocation_absence":absence,"database_marker":lambda *_:None,
                                 "tagged_processes":lambda *_:[],"adopted_processes":lambda:[],
                                 "docker_inventory":lambda *_:[],
                                 "available_ports":lambda *_:[55800,55801]}):
                api["execute_dual_focuses"](root,evidence,row,root,work,inputs,[],{}, {"role":"mock","database":"mock","marker":"mock"},phase,lambda **_:None)
            self.assertEqual(events,[("capacity","before-focus-0"),("capacity","before-focus-db-0"),("create",0),("focus",0),("cleanup",0),("absence",0),
                                     ("capacity","before-focus-3"),("capacity","before-focus-db-3"),("create",3),("focus",3),("cleanup",3),("absence",3)])
            self.assertTrue(all(a["focus_clean"] and len(a["focus_receipt_sha256"])==64 for a in row["focus_allocations"]))
            self.assertFalse((work/"focus-0").exists())
            self.assertFalse((work/"focus-3").exists())
            self.assertTrue(all(a["creation"]=="not-submitted" for a in row["allocations"]))

    def test_focus_cleanup_failure_does_not_mark_receipt_or_allow_canonical(self):
        api=engine();row=row_for(api,"dot",2,2);row["state"]="preparing"
        row["requested_focus_indices"]=[0]
        api["bind_focus_inventory"](row,[0])
        allocated=row["focus_allocations"][0]
        with TemporaryDirectory() as tmp:
            root=Path(tmp);work=root/"work";work.mkdir();inputs=work/"inputs";inputs.mkdir();evidence=root/"evidence";evidence.mkdir()
            def create(*_):
                allocated.update(id="a"*64,creation="verified",pg_scope={})
                return {}
            def phase(name,request,*_,**_options):
                return {"status":"accepted"} if name=="capacity" else {
                    "status":"passed","focus_index":0,"allocation":allocated["identity"]}
            with (patch.dict(api,{"dual_recheck":lambda *_:None,"checkout":lambda origin,target,*_:target.mkdir(),
                                  "copy_cache":lambda *_a,**_kw:None,"create_database":create,
                                  "cleanup_allocation":lambda *_:False,"database_marker":lambda *_:None,"tagged_processes":lambda *_:[],
                                  "adopted_processes":lambda:[]}),
                  self.assertRaisesRegex(ValueError,"focused allocation cleanup unresolved")):
                api["execute_dual_focuses"](root,evidence,row,root,work,inputs,[],{}, {"role":"mock","database":"mock","marker":"mock"},phase,lambda **_:None)
            self.assertFalse(allocated["focus_clean"]);self.assertIsNone(allocated["focus_receipt_sha256"])
            self.assertTrue(all(a["creation"]=="not-submitted" for a in row["allocations"]))

    def test_adapter_cannot_omit_actual_durable_focus_inventory(self):
        api=engine();row=row_for(api,"dot",2,2)
        row["requested_focus_indices"]=[1]
        with self.assertRaisesRegex(ValueError,"omitted or altered"):
            api["bind_focus_inventory"](row,[])
        self.assertNotIn("focus_allocations",row)

    def test_late_focus_forced_observation_failure_never_seals_or_cleans_as_success(self):
        api=engine();row=row_for(api,"dot",2,2);row["state"]="preparing"
        row["requested_focus_indices"]=[0]
        api["bind_focus_inventory"](row,[0]);allocation=row["focus_allocations"][0]
        with TemporaryDirectory() as tmp:
            root=Path(tmp);work=root/"work";work.mkdir();inputs=work/"inputs";inputs.mkdir();evidence=root/"evidence";evidence.mkdir()
            def create(*_):
                allocation.update(id="a"*64,creation="verified",pg_scope={})
                return {}
            def phase(name,request,*_,**_options):
                return {"status":"accepted"} if name=="capacity" else {
                    "status":"passed","focus_index":0,"allocation":allocation["identity"]}
            cleanup=Mock(side_effect=AssertionError("no success cleanup after failed final actual guard"))
            observe=Mock(side_effect=[None,api["ExecutionLimit"]("late owned pressure")])
            with (patch.dict(api,{"dual_recheck":lambda *_:None,"checkout":lambda origin,target,*_:target.mkdir(),
                                  "copy_cache":lambda *_a,**_kw:None,"create_database":create,
                                  "cleanup_allocation":cleanup,"database_marker":lambda *_:None,"tagged_processes":lambda *_:[],
                                  "adopted_processes":lambda:[]}),
                  self.assertRaisesRegex(api["ExecutionLimit"],"late owned pressure")):
                api["execute_dual_focuses"](root,evidence,row,root,work,inputs,[],{}, {"role":"mock","database":"mock","marker":"mock"},phase,observe)
            cleanup.assert_not_called()
            self.assertEqual(observe.call_count,2)
            self.assertFalse(allocation["focus_clean"])
            self.assertFalse(allocation.get("cleanup_intent",False))
            self.assertIsNone(allocation["focus_receipt_sha256"])

    def test_focus_post_test_marker_mismatch_cannot_seal_or_start_canonical(self):
        api=engine();row=row_for(api,"dot",2,2);row["state"]="preparing"
        row["requested_focus_indices"]=[0]
        api["bind_focus_inventory"](row,[0]);allocation=row["focus_allocations"][0]
        with TemporaryDirectory() as tmp:
            root=Path(tmp);work=root/"work";work.mkdir();inputs=work/"inputs";inputs.mkdir();evidence=root/"evidence";evidence.mkdir()
            def create(*_):
                allocation.update(id="a"*64,creation="verified",pg_scope={})
                return {}
            def phase(name,request,*_,**_options):
                return {"status":"accepted"} if name=="capacity" else {
                    "status":"passed","focus_index":0,"allocation":allocation["identity"]}
            cleanup=Mock()
            marker=Mock(side_effect=ValueError("owned role/marker changed"))
            with (patch.dict(api,{"dual_recheck":lambda *_:None,"checkout":lambda origin,target,*_:target.mkdir(),
                                  "copy_cache":lambda *_a,**_kw:None,"create_database":create,
                                  "cleanup_allocation":cleanup,"database_marker":marker,
                                  "tagged_processes":lambda *_:[],"adopted_processes":lambda:[]}),
                  self.assertRaisesRegex(ValueError,"role/marker changed")):
                api["execute_dual_focuses"](root,evidence,row,root,work,inputs,[],{},
                                           {"role":"mock","database":"mock","marker":"mock"},phase,lambda **_:None)
            marker.assert_called_once_with("a"*64,{},"mock","mock","mock:"+allocation["identity"])
            cleanup.assert_not_called()
            self.assertFalse(allocation["focus_clean"])
            self.assertTrue(all(a["creation"]=="not-submitted" for a in row["allocations"]))
