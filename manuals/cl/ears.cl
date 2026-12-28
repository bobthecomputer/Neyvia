CL 1
L ears v1 -- Hear an audio file or film. Times are seconds on the picture clock.
S audio.timeline = perception.observe(layer="audio",source={"path":"film.mp4"})
M Read each event's ref and the observation handle. Repeating the same observation after an edit returns JSON Patch.
M Open a moment with perception.observe(layer="audio",source={"path":"film.mp4","handle":"OBSERVATION","arguments":{"event":"REF","view":"clip"}}). Views are clip, spectrogram and words. Optional time inside the event pages longer spans in eight-second windows.
M Music, effects, sections and beat affinity are estimates. Open the audio before making an edit. Speech times come from the installed English decoder.
M In stereo mixes a centered-voice estimate is possible where flanking music has a stable mid/side balance. Each estimate is labelled.
M Re-reviewing a flattened file at the same path can measure newly added centered speech against an observed music bed. The unchanged samples before and after the utterance must match.
X Missing stems -> embed time-aligned isolated audio tracks titled speech and music after the primary mix for measured relative levels and ducking.
P listen(path): perception.observe(layer="audio",source={"path":path})
C ears.verify samples: coverage.duration > 0 -- block no decoded audio
-- @predicate {"id":"ears.clip","domains":["ears"],"condition":{"all":[{"field":"kind","op":"eq","value":"clip"},{"field":"measurements.railSamples","op":"ge","value":1}]},"severity":"warning","evidence":["attributes.line","measurements.railSamples"],"fix":{"action":"lower-hit-gain","arguments":{}}}
-- @predicate {"id":"ears.dropout","domains":["ears"],"condition":{"all":[{"field":"kind","op":"eq","value":"dropout"},{"field":"measurements.seconds","op":"ge","value":0.25}]},"severity":"warning","evidence":["attributes.line","measurements.seconds"],"fix":{"action":"restore-audio-window","arguments":{}}}
-- @predicate {"id":"ears.mask","domains":["ears"],"condition":{"all":[{"field":"kind","op":"eq","value":"mask"},{"field":"measurements.overDb","op":"ge","value":3}]},"severity":"warning","evidence":["attributes.line","measurements.overDb"],"fix":{"action":"lower-music-under-speech","arguments":{}}}
-- @predicate {"id":"ears.off-beat","domains":["ears"],"condition":{"all":[{"field":"kind","op":"eq","value":"off-beat"},{"field":"measurements.framesApart","op":"ge","value":2}]},"severity":"warning","evidence":["attributes.line","measurements.framesApart"],"fix":{"action":"align-cut-to-hit","arguments":{}}}
