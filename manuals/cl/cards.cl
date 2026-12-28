CL 1
L cards v1 -- Authored executable manual
-- @manual {"chapters":{"overview":{"title":"Cards that learn: fewer, better chat cards from the person's picks, removals and skips"}},"clVersion":"1.1","id":"cards","kind":"workflow","schema":"neyvia.manual.v1","schemas":{"neyvia.cards.check":"t2","neyvia.cards.sense":"t1"},"tool_metadata":{"neyvia.cards.check":{"mutability_class":"read"},"neyvia.cards.sense":{"mutability_class":"read"}}}
T t1 json:"{\"type\":\"object\",\"properties\":{\"text\":{\"type\":\"string\",\"description\":\"The request this turn answers (optional).\"}}}"
T t2 json:"{\"type\":\"object\",\"properties\":{}}"
T t3 json:"{\"type\":\"object\"}"
T t4{..}
L cards.overview v1 -- Cards that learn: fewer, better chat cards from the person's picks, removals and skips
-- @record {"chapter":"overview","data":{"effect":"Read what the chat's cards learned from the person's picks, removals and ignored cards, per card kind and task kind: which kinds are held back (answered in plain words instead), the device they answer from, and with text the one line an agent should follow before writing its own cards.","pre":"None; text is the request the turn answers.","returns":{"$cl_type":"t3"},"reversible":true,"schema":"neyvia.cards.sense","tool":"neyvia.cards.sense"},"key":"sense","section":"actions"}
A neyvia.cards.sense(text?:json:"{\"type\":\"string\",\"description\":\"The request this turn answers (optional).\"}") -> json:"{\"type\":\"object\"}" -- Read what the chat's cards learned from the person's picks, removals and ignored cards, per card kind and task kind: which kinds are held back (answered in plain words instead), the device they answer from, and with text the one line an agent should follow before writing its own cards.
C neyvia.cards.sense learned:matches(neyvia.cards.sense() {required:["rows" "holdAfter" "note"] type:"object"})
-- @record {"chapter":"overview","data":{"effect":"Run the card-learning contracts in a walled folder: picks keep a kind, three misses hold it per task kind, one in five still shows, a pick lifts the hold, ignored cards count, a card read twice counts once, the agent line, and the real turn boundary holding a brief card. No model call.","pre":"None.","returns":{"$cl_type":"t3"},"reversible":true,"schema":"neyvia.cards.check","tool":"neyvia.cards.check"},"key":"check","section":"actions"}
A neyvia.cards.check() -> json:"{\"type\":\"object\"}" ! -- Run the card-learning contracts in a walled folder: picks keep a kind, three misses hold it per task kind, one in five still shows, a pick lifts the hold, ignored cards count, a card read twice counts once, the agent line, and the real turn boundary holding a brief card. No model call.
C neyvia.cards.check contracts-pass:matches(neyvia.cards.check() {properties:{modelCalls:{const:0} passed:{const:true}} required:["modelCalls" "passed"] type:"object"})
-- @record {"chapter":"overview","data":{"args":{},"expect":{"op":"schema","path":"","schema":{"properties":{"modelCalls":{"const":0},"passed":{"const":true}},"required":["modelCalls","passed"],"type":"object"}},"tool":"neyvia.cards.check"},"key":"contracts-pass","section":"checks"}
C neyvia.cards.check contracts-pass:matches(neyvia.cards.check() {properties:{modelCalls:{const:0} passed:{const:true}} required:["modelCalls" "passed"] type:"object"})
-- @record {"chapter":"overview","data":{"args":{},"expect":{"op":"schema","path":"","schema":{"required":["rows","holdAfter","note"],"type":"object"}},"tool":"neyvia.cards.sense"},"key":"learned","section":"checks"}
C neyvia.cards.sense learned:matches(neyvia.cards.sense() {required:["rows" "holdAfter" "note"] type:"object"})
-- @record {"chapter":"overview","data":{"goal":"Prove the card-learning promises offline","inputs":{"$cl_type":"t4"},"steps":[{"action":"check","args":{},"check":"contracts-pass","save":"contracts"}]},"key":"contracts","section":"procedures"}
P contracts():contracts=neyvia.cards.check() C contracts-pass -- Prove the card-learning promises offline
V P contracts -> script why:"typed manual runner; stops at every judgement"
-- @record {"chapter":"overview","data":{"goal":"Read what the cards learned","inputs":{"$cl_type":"t4"},"steps":[{"action":"sense","args":{},"check":"learned","save":"learned"}]},"key":"read-learned","section":"procedures"}
P read-learned():learned=neyvia.cards.sense() C learned -- Read what the cards learned
V P read-learned -> script why:"typed manual runner; stops at every judgement"
-- @record {"chapter":"overview","data":{"failure":"Asking the person to rate or label a card.","recovery":"Cards learn from what they do: a pick, a removal, or a card left unanswered until the chat moved on."},"key":"0","section":"pitfalls"}
X Asking the person to rate or label a card. -> Cards learn from what they do: a pick, a removal, or a card left unanswered until the chat moved on.
-- @record {"chapter":"overview","data":{"failure":"Writing a choice card for a kind of task where the person keeps removing them.","recovery":"Follow the turn's card line (cards.sense text=...): give those choices in plain text."},"key":"1","section":"pitfalls"}
X Writing a choice card for a kind of task where the person keeps removing them. -> Follow the turn's card line (cards.sense text=...): give those choices in plain text.
-- @record {"chapter":"overview","data":{"failure":"Ten options on a phone.","recovery":"On a phone the card keeps the question and the first decision; details fold under Details. Agents keep to three choices when the person answers from their phone."},"key":"2","section":"pitfalls"}
X Ten options on a phone. -> On a phone the card keeps the question and the first decision; details fold under Details. Agents keep to three choices when the person answers from their phone.
-- @record {"chapter":"overview","data":"Task kinds come from the request's words (small fix, large task, planning, open design, risky change, question, everyday task), not from a model.","key":"0","section":"frontier"}
F Task kinds come from the request's words (small fix, large task, planning, open design, risky change, question, everyday task), not from a model.
-- @record {"chapter":"overview","data":"Store: <state>/.neyvia/card-sense/events.jsonl; written by report card reads, picks and removals (with kind and device) and by Neyvia's own brief and first-look cards (shown or held).","key":"0","section":"guidance"}
M cards "Store: <state>/.neyvia/card-sense/events.jsonl; written by report card reads, picks and removals (with kind and device) and by Neyvia's own brief and first-look cards (shown or held)." src:"authored manual" state:verified
-- @record {"chapter":"overview","data":"A held kind is retried once in five so a habit can change back; a pick on it lifts the hold at once.","key":"1","section":"guidance"}
M cards "A held kind is retried once in five so a habit can change back; a pick on it lifts the hold at once." src:"authored manual" state:verified
-- @record {"chapter":"overview","data":"Source: src/grant_agent/card_sense.py; renderer: web/src/neyvia/next/NxGenUi.jsx (PhoneShape); contracts: card_sense_contracts.py.","key":"2","section":"guidance"}
M cards "Source: src/grant_agent/card_sense.py; renderer: web/src/neyvia/next/NxGenUi.jsx (PhoneShape); contracts: card_sense_contracts.py." src:"authored manual" state:verified
