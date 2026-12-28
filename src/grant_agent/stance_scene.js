// Sample Stance's HUD and Three.js render inputs after its animation callback.
// No Fight object, opponent AI, timers, save data or combat commands are read.
({hz}) => {
  const game = window.stance;
  const el = id => document.getElementById(id);
  const started = performance.now();
  let rules = [], rows = [], previous = {}, sampled = -Infinity;
  let previousGlint = 0, previousTrail = false, firstAttack = null;
  let guard = false, finished = false, frames = 0, revision = 0;
  let cues = new Map(), lastFire = new Map();
  const stamp = () => +(performance.now() - started).toFixed(2);
  function key(type, key) {
    window.dispatchEvent(new KeyboardEvent(type, {key, bubbles:true, cancelable:true}));
  }
  function release() {
    if (guard) key('keyup', ' ');
    guard = false;
  }
  function observe() {
    const foe = el('foe'), me = el('me');
    const bars = (node, field) => Math.round(100 * Number(node.style.getPropertyValue('--' + field)));
    const visible = foe.classList.contains('on');
    // Enemy actors are in the yard. First-person arms attach to the camera.
    const actors = game.yard.scene.children.filter(node => node.visible && node.userData.weapon);
    const actor = actors.sort((a,b) => b.position.z - a.position.z)[0];
    let intensity = 0;
    actor?.userData.weapon.traverse(part => {
      if (part.userData.own) intensity = Math.max(intensity, part.material.emissiveIntensity || 0);
    });
    // The first trail belongs to the player. Enemy trail brightness is the RGB
    // vertex attribute used to draw the additive ribbon, including its fade.
    const trail = game.fx.trails.slice(1).some(t =>
      t.mesh.parent && t.mesh.geometry.attributes.color.array[3] > 0.1);
    const now = stamp();
    if (visible && intensity > previousGlint + 0.12) cues.set('wind', now);
    if (visible && trail && !previousTrail) {
      cues.set('attack', now);
      firstAttack = now;
    }
    if (visible && !trail && previousTrail) cues.set('opening', now);
    previousTrail = trail;
    previousGlint = intensity;
    const banner = el('banner').classList.contains('on') ? el('banner').querySelector('b').textContent : '';
    const result = banner === 'You fall' ? 'loss' : banner === 'Ser Aldric is dead' ? 'win' : '';
    return {player:'you', foe:visible ? foe.querySelector('.name').textContent : 'none',
      hp:bars(me,'hp'), stamina:bars(me,'st'), foeHp:visible ? bars(foe,'hp') : 0,
      posture:visible ? bars(foe,'po') : 0, flash:el('flash').classList.contains('on') ? el('flash').textContent : '', result};
  }
  function frame() {
    if (!el('fight').classList.contains('on')) { requestAnimationFrame(frame); return; }
    const scene = observe(), now = stamp();
    if (now - sampled >= 1000 / hz - 0.5 || scene.result) {
      sampled = now;
      frames++;
      const lines = [];
      for (const [field, value] of Object.entries(scene)) {
        if (previous[field] !== value) lines.push('D ' + field + ' ' + JSON.stringify(value));
      }
      for (const [cue,onset] of cues) lines.push('D cue ' + cue + ' onsetMs=' + onset);
      if (!scene.result && scene.foe !== 'none') {
        for (const [i, rule] of rules.entries()) {
          if (rule.cue !== 'rhythm' && !cues.has(rule.cue)) continue;
          if (now - (lastFire.get(i) ?? -Infinity) < rule.cooldown) continue;
          lastFire.set(i, now);
          release();
          if (rule.key === 'Space') { key('keydown',' '); guard = true; }
          else { key('keydown',rule.key); key('keyup',rule.key); }
          const delivered = stamp();
          const dt = rule.cue === 'rhythm' ? null : +(delivered - cues.get(rule.cue)).toFixed(2);
          lines.push('D input ' + rule.key + ' rule=' + (i+1) + ' atMs=' + delivered + ' cueLatencyMs=' + dt);
          if (guard && firstAttack !== null) {
            lines.push('D defense latencyMs=' + (delivered-firstAttack).toFixed(2));
            firstAttack = null;
          }
        }
      }
      if (lines.length) rows.push({tMs:now, revision, lines});
      previous = scene;
      cues.clear();
      if (scene.result) { release(); finished = true; return; }
    }
    requestAnimationFrame(frame);
  }
  window.stanceWatch = {
    install(list, rev) { if (finished) throw Error("Fight finished"); release(); rules = list; revision = rev; lastFire.clear(); cues.clear(); },
    drain() { const batches = rows; rows = []; return {frames,batches,finished,result:previous.result || ""}; }
  };
  requestAnimationFrame(frame);
}
