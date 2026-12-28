"""Bounded paired-only native entity observations; no game writes or VM helper."""
import hashlib
import json
import re

_READ_OPS = {"SafeCast","JNotNull","Bool","Ret","NullCheck","Field","GetTID","Switch",
    "JAlways","GetType","ToInt","ToSFloat","JEq","Null","JNotEq","GetThis","Mov",
    "JNull","Int","JFalse","Label","ArraySize","JSGte","GetArray","Incr"}
_NATIVE_LEAVES = {"native std@get_virtual_value", "native std@type_safe_cast"}


def _validate_predicate(recipe, entry, pins):
    if not isinstance(pins,dict) or not 1 <= len(pins) <= 4:
        raise ValueError("Native class predicate requires a bounded read-only closure")
    functions = {f["findex"]:f for f in recipe.model["functions"]}
    seen=set()
    def check(index):
        if index in seen:return
        if index not in functions or str(index) not in pins:
            raise ValueError("Unpinned native class predicate closure")
        seen.add(index);ops=functions[index]["ops"]
        if len(ops)>128 or hashlib.sha256(json.dumps(ops,separators=(",",":")).encode()).hexdigest()!=pins[str(index)]:
            raise ValueError("Native class predicate source-body pin changed")
        for name,args in ops:
            if name in {"Call1","Call2"}:
                callee=args[1]
                if recipe.model["names"].get(callee) not in _NATIVE_LEAVES:check(callee)
            elif name not in _READ_OPS:
                raise ValueError("Effectful or unsupported class predicate operation: "+name)
    check(entry)
    if {str(index) for index in seen} != set(pins):
        raise ValueError("Predicate closure pins must exactly match read bodies")


def validate_navigation(recipe,spec):
    if spec is None:return None
    if not isinstance(spec,dict) or type(spec.get("enabled")) is not bool:
        raise ValueError("Navigation requires explicit boolean enabled")
    if not spec["enabled"]:return None
    if set(spec)!={"enabled","expectedSha256","sources","getElementFunction","instanceOfFunction",
                    "readOnlyFunctions","maxScanPerSource","maxEntriesPerGroup","groups"}:
        raise ValueError("Navigation v2 requires exact bounded descriptors")
    if spec["expectedSha256"]!=recipe.model.get("sha256"):
        raise ValueError("Navigation source SHA changed")
    sources,groups=spec["sources"],spec["groups"]
    scan,rows=spec["maxScanPerSource"],spec["maxEntriesPerGroup"]
    if type(scan) is not int or not 1<=scan<=4096 or type(rows) is not int or not 1<=rows<=64:
        raise ValueError("Navigation scan/output bounds invalid")
    if not isinstance(sources,dict) or not 1<=len(sources)<=4 or len(sources)*scan>8192:
        raise ValueError("Navigation source scan budget exceeded")
    if not isinstance(groups,dict) or not 1<=len(groups)<=8 or len(groups)*rows>256:
        raise ValueError("Navigation output budget exceeded")
    for name,source in sources.items():
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}",name):
            raise ValueError("Invalid navigation source name")
        if not isinstance(source,dict) or set(source)!={"global","path"}:
            raise ValueError("Navigation source requires actual global/field path")
        gi,path=source["global"],source["path"]
        if type(gi) is not int or not 0<=gi<len(recipe.model["globals"]):
            raise ValueError("Navigation source must start at original global")
        if not isinstance(path,list) or not 1<=len(path)<=8 or any(not isinstance(p,str) for p in path):
            raise ValueError("Navigation source requires bounded path")
        ti=recipe.model["globals"][gi]
        for field in path:_,ti=recipe.field(ti,field)
        if ti!=recipe.type("hl.types.ArrayObj"):
            raise ValueError("Navigation source path must resolve to actual native ArrayObj")
    for key,name,args,ret in (("getElementFunction","hl.types.ArrayObj.getDyn",["hl.types.ArrayObj","i32"],"dyn"),
                              ("instanceOfFunction","Std.is",["dyn","dyn"],"bool")):
        fi,sig=recipe.function(spec[key])
        if recipe.model["names"].get(fi)!=name or sig!=recipe.signature([recipe.type(t) for t in args],recipe.type(ret)):
            raise ValueError("Native array/class predicate ABI changed")
    _validate_predicate(recipe,spec["instanceOfFunction"],spec["readOnlyFunctions"])
    used={"schema","available","readError","focusedUid","coverageComplete","sources"}
    for name,group in groups.items():
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}",name):
            raise ValueError("Invalid navigation group key")
        keys={name,*(name+s for s in ("MatchedCount","EntriesEmitted","SampleLimit","Truncated","CoverageComplete"))}
        if used & keys:raise ValueError("Navigation group collides with JSON metadata")
        used.update(keys)
        if not isinstance(group,dict) or set(group)!={"classGlobal","classType","elementType","fields"}:
            raise ValueError("Native group class/field descriptor invalid")
        gi=group["classGlobal"]
        if type(gi) is not int or not 0<=gi<len(recipe.model["globals"]) or recipe.model["globals"][gi]!=recipe.type(group["classType"]):
            raise ValueError("Original class-global type changed")
        owner=recipe.type(group["elementType"]);fields=group["fields"]
        if not isinstance(fields,dict) or not 1<=len(fields)<=16:
            raise ValueError("Navigation requires1..16 primitive fields")
        for key,field in fields.items():
            if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}",key) or not isinstance(field,str):
                raise ValueError("Invalid native field mapping")
            if recipe.model["types"][recipe.field(owner,field)[1]]["kind"] not in {"i32","f64","bool"}:
                raise ValueError("Navigation permits only exact primitive native fields")
    hero=recipe.model["globals"][recipe.profile["hero"]["global"]]
    for field in recipe.profile["hero"]["path"]:_,hero=recipe.field(hero,field)
    focused=recipe.field(hero,"focused")[1]
    if focused!=recipe.type("Entity") or recipe.field(focused,"__uid")[1]!=recipe.type("i32"):
        raise ValueError("Native focused UID ABI changed")
    return spec


def _focused_uid(fn):
    r = fn.recipe
    joined = fn.reg(r.type("String"))
    hero = fn.global_(r.profile["hero"]["global"])
    for field in r.profile["hero"]["path"]:
        fn.branch("JNull", hero, target="navFocusAbsent")
        hero = fn.field(hero, field)
    fn.branch("JNull", hero, target="navFocusAbsent")
    focused = fn.field(hero,"focused")
    fn.branch("JNull", focused, target="navFocusAbsent")
    fn.emit("Mov", joined, fn.number_string(fn.field(focused,"__uid")))
    fn.branch("JAlways", target="navFocusReady")
    fn.label("navFocusAbsent"); fn.emit("Mov",joined,fn.literal("null"))
    fn.label("navFocusReady")
    return joined


def emit_navigation(fn,spec):
    from .rea_hashlink_observer import _json_piece
    r=fn.recipe
    answer=fn.reg(r.type("String"))
    empty=',"coverageComplete":false,"focusedUid":null,"sources":null'+''.join(',"'+n+'":null' for n in spec["groups"])+"}"
    absent=fn.literal('{"schema":"neyvia.hashlink.navigation/2","available":false,"readError":null'+empty)
    failed=fn.literal('{"schema":"neyvia.hashlink.navigation/2","available":false,"readError":"native_read_failed"'+empty)
    error=fn.reg(r.type("dyn"));fn.branch("Trap",error,target="navFailed")
    source_coverage=fn.reg(r.type("bool"));fn.emit("Bool",source_coverage,1)
    source_count=fn.integer(0);group_state={};source_state={}
    for name,group in spec["groups"].items():
        cls=fn.global_(group["classGlobal"]);fn.branch("JNull",cls,target="navAbsent")
        group_state[name]={"class":cls,"text":fn.literal("["),"matched":fn.integer(0),"emitted":fn.integer(0)}
    for source_name,source in spec["sources"].items():
        prefix="nav_"+source_name+"_"
        available=fn.reg(r.type("bool"));fn.emit("Bool",available,0)
        complete=fn.reg(r.type("bool"));fn.emit("Bool",complete,0)
        length_json=fn.literal("null");visited_json=fn.literal("null");truncated_json=fn.literal("null")
        array=fn.global_(source["global"])
        for field in source["path"]:
            fn.branch("JNull",array,target=prefix+"absent");array=fn.field(array,field)
        fn.branch("JNull",array,target=prefix+"absent")
        fn.emit("Bool",available,1);fn.emit("Incr",source_count)
        length=fn.field(array,"length");index=fn.integer(0)
        fn.label(prefix+"scan");fn.emit("Label")
        fn.branch("JSGte",index,length,target=prefix+"finished")
        fn.branch("JSGte",index,fn.integer(spec["maxScanPerSource"]),target=prefix+"finished")
        raw=fn.call(spec["getElementFunction"],array,index);fn.emit("Incr",index)
        fn.branch("JNull",raw,target=prefix+"scan")
        for name,group in spec["groups"].items():
            state=group_state[name];next_group=prefix+name+"_next"
            matches=fn.call(spec["instanceOfFunction"],raw,state["class"])
            fn.branch("JFalse",matches,target=next_group);fn.emit("Incr",state["matched"])
            fn.branch("JSGte",state["emitted"],fn.integer(spec["maxEntriesPerGroup"]),target=next_group)
            mob=fn.reg(r.type(group["elementType"]));fn.emit("SafeCast",mob,raw)
            fn.branch("JEq",state["emitted"],fn.integer(0),target=prefix+name+"_fields")
            fn.emit("Mov",state["text"],fn.concat(state["text"],fn.literal(",")))
            fn.label(prefix+name+"_fields");item=fn.literal("{")
            for i,(key,field) in enumerate(group["fields"].items()):
                item=fn.concat(item,_json_piece(fn,("," if i else "")+json.dumps(key)+":",fn.field(mob,field)))
            fn.emit("Mov",state["text"],fn.concat(state["text"],item,fn.literal("}")))
            fn.emit("Incr",state["emitted"]);fn.label(next_group)
        fn.branch("JAlways",target=prefix+"scan")
        fn.label(prefix+"finished")
        fn.emit("Mov",length_json,fn.number_string(length));fn.emit("Mov",visited_json,fn.number_string(index))
        fn.branch("JSGte",index,length,target=prefix+"complete")
        fn.emit("Mov",truncated_json,fn.literal("true"));fn.emit("Bool",source_coverage,0)
        fn.branch("JAlways",target=prefix+"done")
        fn.label(prefix+"complete");fn.emit("Bool",complete,1);fn.emit("Mov",truncated_json,fn.literal("false"))
        fn.branch("JAlways",target=prefix+"done")
        fn.label(prefix+"absent");fn.emit("Bool",source_coverage,0)
        fn.label(prefix+"done")
        source_state[source_name]={"available":available,"complete":complete,"length":length_json,"visited":visited_json,"truncated":truncated_json}
    fn.branch("JEq",source_count,fn.integer(0),target="navAbsent")
    coverage=fn.reg(r.type("bool"));fn.emit("Mov",coverage,source_coverage)
    for name,state in group_state.items():
        truncated=fn.reg(r.type("bool"));fn.emit("Bool",truncated,0)
        complete=fn.reg(r.type("bool"));fn.emit("Mov",complete,source_coverage)
        fn.branch("JSGte",state["emitted"],state["matched"],target="nav_"+name+"_coverage")
        fn.emit("Bool",truncated,1);fn.emit("Bool",complete,0);fn.emit("Bool",coverage,0)
        fn.label("nav_"+name+"_coverage");state.update(truncated=truncated,complete=complete)
    text=fn.concat(fn.literal('{"schema":"neyvia.hashlink.navigation/2","available":true,"readError":null'),
        _json_piece(fn,',"coverageComplete":',coverage),fn.literal(',"focusedUid":'),_focused_uid(fn),fn.literal(',"sources":{'))
    for i,(name,state) in enumerate(source_state.items()):
        text=fn.concat(text,fn.literal(("," if i else "")+json.dumps(name)+':{"arrayLength":'),state["length"],
            fn.literal(',"entriesVisited":'),state["visited"],fn.literal(',"scanLimit":'+str(spec["maxScanPerSource"])),
            fn.literal(',"truncated":'),state["truncated"],_json_piece(fn,',"available":',state["available"]),
            _json_piece(fn,',"coverageComplete":',state["complete"]),fn.literal("}"))
    text=fn.concat(text,fn.literal("}"))
    for name,state in group_state.items():
        text=fn.concat(text,fn.literal(',"'+name+'":'),state["text"],fn.literal("]"),
            _json_piece(fn,',"'+name+'MatchedCount":',state["matched"]),
            _json_piece(fn,',"'+name+'EntriesEmitted":',state["emitted"]),
            fn.literal(',"'+name+'SampleLimit":'+str(spec["maxEntriesPerGroup"])),
            _json_piece(fn,',"'+name+'Truncated":',state["truncated"]),
            _json_piece(fn,',"'+name+'CoverageComplete":',state["complete"]))
    fn.emit("Mov",answer,fn.concat(text,fn.literal("}")))
    fn.emit("EndTrap",1);fn.branch("JAlways",target="navDone")
    fn.label("navAbsent");fn.emit("EndTrap",1);fn.emit("Mov",answer,absent);fn.branch("JAlways",target="navDone")
    fn.label("navFailed");fn.emit("Mov",answer,failed)
    fn.label("navDone")
    return answer
