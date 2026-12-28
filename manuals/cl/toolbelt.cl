CL 1
L toolbelt v1 -- Authored executable manual
-- @manual {"chapters":{"overview":{"title":"Per-model toolbelts: each model's best tools first, from measured results"}},"clVersion":"1.1","id":"toolbelt","kind":"workflow","schema":"neyvia.manual.v1","schemas":{"neyvia.toolbelt.check":"t2","neyvia.toolbelt.recommend":"t1"},"tool_metadata":{"neyvia.toolbelt.check":{"mutability_class":"read"},"neyvia.toolbelt.recommend":{"mutability_class":"read"}}}
T t1{model:json:"{\"type\":\"string\",\"description\":\"A model id or picker route, e.g. gemini-4-neon\"}" size?:2..12 ..}
T t2 json:"{\"type\":\"object\",\"properties\":{}}"
T t3 json:"{\"type\":\"object\"}"
T t4{..}
T t5{model:str ..}
L toolbelt.overview v1 -- Per-model toolbelts: each model's best tools first, from measured results
-- @record {"chapter":"overview","data":{"effect":"Read the measured toolbelt for one model: tools ranked by what worked for it (calls, failures, wrong arguments, seconds), its family's numbers for a new model, everyone's otherwise, one rarely-tried tool to explore, the tools it struggled with and why, and the line the model picker shows.","pre":"A model id or picker route.","returns":{"$cl_type":"t3"},"reversible":true,"schema":"neyvia.toolbelt.recommend","tool":"neyvia.toolbelt.recommend"},"key":"recommend","section":"actions"}
A neyvia.toolbelt.recommend(model:json:"{\"type\":\"string\",\"description\":\"A model id or picker route, e.g. gemini-4-neon\"}" size?:2..12) -> json:"{\"type\":\"object\"}" -- Read the measured toolbelt for one model: tools ranked by what worked for it (calls, failures, wrong arguments, seconds), its family's numbers for a new model, everyone's otherwise, one rarely-tried tool to explore, the tools it struggled with and why, and the line the model picker shows.
C neyvia.toolbelt.recommend belt-measured:matches(neyvia.toolbelt.recommend(model:model) {properties:{basis:{enum:["own" "family" "everyone" "none"]} catalogReachable:{const:true}} required:["basis" "calls" "line" "catalogReachable"] type:"object"})
-- @record {"chapter":"overview","data":{"effect":"Run the toolbelt contracts on stand-in measurements: ranking by results, family prior, explore slot, struggles named, felt notes as tie-breaker only, turn line, search order, picker line, tool seconds recorded. No model call.","pre":"None.","returns":{"$cl_type":"t3"},"reversible":true,"schema":"neyvia.toolbelt.check","tool":"neyvia.toolbelt.check"},"key":"check","section":"actions"}
A neyvia.toolbelt.check() -> json:"{\"type\":\"object\"}" ! -- Run the toolbelt contracts on stand-in measurements: ranking by results, family prior, explore slot, struggles named, felt notes as tie-breaker only, turn line, search order, picker line, tool seconds recorded. No model call.
C neyvia.toolbelt.check contracts-pass:matches(neyvia.toolbelt.check() {properties:{modelCalls:{const:0} passed:{const:true}} required:["modelCalls" "passed"] type:"object"})
-- @record {"chapter":"overview","data":{"args":{},"expect":{"op":"schema","path":"","schema":{"properties":{"modelCalls":{"const":0},"passed":{"const":true}},"required":["modelCalls","passed"],"type":"object"}},"tool":"neyvia.toolbelt.check"},"key":"contracts-pass","section":"checks"}
C neyvia.toolbelt.check contracts-pass:matches(neyvia.toolbelt.check() {properties:{modelCalls:{const:0} passed:{const:true}} required:["modelCalls" "passed"] type:"object"})
-- @record {"chapter":"overview","data":{"args":{"model":{"$input":"model"}},"expect":{"op":"schema","path":"","schema":{"properties":{"basis":{"enum":["own","family","everyone","none"]},"catalogReachable":{"const":true}},"required":["basis","calls","line","catalogReachable"],"type":"object"}},"tool":"neyvia.toolbelt.recommend"},"key":"belt-measured","section":"checks"}
C neyvia.toolbelt.recommend belt-measured:matches(neyvia.toolbelt.recommend(model:model) {properties:{basis:{enum:["own" "family" "everyone" "none"]} catalogReachable:{const:true}} required:["basis" "calls" "line" "catalogReachable"] type:"object"})
-- @record {"chapter":"overview","data":{"goal":"Prove the toolbelt promises offline","inputs":{"$cl_type":"t4"},"steps":[{"action":"check","args":{},"check":"contracts-pass","save":"contracts"}]},"key":"contracts","section":"procedures"}
P contracts():contracts=neyvia.toolbelt.check() C contracts-pass -- Prove the toolbelt promises offline
V P contracts -> script why:"typed manual runner; stops at every judgement"
-- @record {"chapter":"overview","data":{"goal":"Read one model's measured toolbelt","inputs":{"$cl_type":"t5"},"steps":[{"action":"recommend","args":{"model":{"$input":"model"}},"check":"belt-measured","save":"belt"}]},"key":"belt-for-model","section":"procedures"}
P belt-for-model(model:str):belt=neyvia.toolbelt.recommend(model:model) C belt-measured -- Read one model's measured toolbelt
V P belt-for-model -> script why:"typed manual runner; stops at every judgement"
-- @record {"chapter":"overview","data":{"failure":"Treating the toolbelt as a list of the only allowed tools.","recovery":"The belt only comes first; every other tool stays reachable through neyvia.tools.search."},"key":"0","section":"pitfalls"}
X Treating the toolbelt as a list of the only allowed tools. -> The belt only comes first; every other tool stays reachable through neyvia.tools.search.
-- @record {"chapter":"overview","data":{"failure":"Ranking a tool high from three lucky calls.","recovery":"The rank uses the lower bound of the success rate, so few calls rank below many mostly-good ones."},"key":"1","section":"pitfalls"}
X Ranking a tool high from three lucky calls. -> The rank uses the lower bound of the success rate, so few calls rank below many mostly-good ones.
-- @record {"chapter":"overview","data":{"failure":"Quoting a felt note as proof that a tool works.","recovery":"Feelings only break ties between tools with equal measured results."},"key":"2","section":"pitfalls"}
X Quoting a felt note as proof that a tool works. -> Feelings only break ties between tools with equal measured results.
-- @record {"chapter":"overview","data":"Per-call seconds are recorded from 20 Nov onwards; older rows count calls and failures without time.","key":"0","section":"frontier"}
F Per-call seconds are recorded from 20 Nov onwards; older rows count calls and failures without time.
-- @record {"chapter":"overview","data":"The efficiency research log is study-level, so it is reported as a count of studies on the model, not as a tool rank.","key":"1","section":"frontier"}
F The efficiency research log is study-level, so it is reported as a count of studies on the model, not as a tool rank.
-- @record {"chapter":"overview","data":"The belt's basis is said plainly: own (30 or more of this model's tool calls), family (a new model such as Gemini 4 Neon uses its family's), everyone, or none yet.","key":"0","section":"guidance"}
M toolbelt "The belt's basis is said plainly: own (30 or more of this model's tool calls), family (a new model such as Gemini 4 Neon uses its family's), everyone, or none yet." src:"authored manual" state:verified
-- @record {"chapter":"overview","data":"Chats on a model get one turn line with their belt and native chats search their belt tools first among matches (NEYVIA_TOOLBELT).","key":"1","section":"guidance"}
M toolbelt "Chats on a model get one turn line with their belt and native chats search their belt tools first among matches (NEYVIA_TOOLBELT)." src:"authored manual" state:verified
-- @record {"chapter":"overview","data":"Source: src/grant_agent/model_toolbelt.py; data: model_tool_intelligence feedback rows with the model; contracts: model_toolbelt_contracts.py.","key":"2","section":"guidance"}
M toolbelt "Source: src/grant_agent/model_toolbelt.py; data: model_tool_intelligence feedback rows with the model; contracts: model_toolbelt_contracts.py." src:"authored manual" state:verified
