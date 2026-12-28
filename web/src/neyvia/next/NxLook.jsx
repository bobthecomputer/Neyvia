import { useCallback, useEffect, useId, useRef, useState } from "react";
import { m } from "motion/react";
import { Check, ImagePlus, Palette } from "lucide-react";

import { Button, Segmented, radioGroupKeys } from "./nxPrimitives.jsx";
import { Setting, SettingError, Switch } from "./NxSettingsKit.jsx";
import { BLUR_MAX, DIM_MAX, FONTS, GRAIN, PRESETS, SWATCHES, TEXT_SIZES, isDay, normalizeLook, shownColor, toMinutes } from "./nxLookModel.js";
import { uploadBackground, useLookView } from "./nxLookApi.js";
import { getOs, os, useOs } from "./nxOsStore.js";
import { THEME_DAYPAIR, THEME_LABELS } from "./nxThemeRegistry.js";
import { explainSettingsError, holdLook, saveSettings } from "./nxSettingsApi.js";
import { SPRING } from "./nxSpring.js";

// The look's own settings: text size (Basics), background, typeface and following the sun (Fonts and background). Every
// choice shows at once and is saved on the PC (canonical Settings `look`); sliders save when they settle. The contrast guard (nxLookModel.resolveBackground)
// raises the dim whenever a background would make body text hard to read.

const withPatch = (look, patch) => ({ ...look, ...patch, background: { ...look?.background, ...patch.background } });

/** Apply a look at once; save it on the PC (after `wait` ms of quiet, for sliders). Until then what shows is newer than
 *  anything the PC answers (holdLook). Only what was changed here is put on top of the look at that moment, so two
 *  settings changed one after the other never undo each other. */
export function useLookSaver() {
  const [error, setError] = useState("");
  const timer = useRef(0);
  const pending = useRef(null); // { patch, release }
  const flush = useCallback(async () => {
    const waiting = pending.current;
    pending.current = null;
    if (!waiting) return;
    const look = normalizeLook(withPatch(getOs().look, waiting.patch));
    if (JSON.stringify(look) !== JSON.stringify(getOs().look)) os.setLook(look);
    const saving = saveSettings({ look });
    waiting.release();
    try { await saving; setError(""); }
    catch (failure) {
      setError(explainSettingsError(failure).message);
      const saved = getOs().prefs?.settings?.look;
      if (saved) os.setLook(saved);
    }
  }, []);
  const change = useCallback((patch, wait = 0) => {
    os.setLook(withPatch(getOs().look, patch));
    pending.current = { patch: withPatch(pending.current?.patch, patch), release: pending.current?.release || holdLook() };
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), wait);
  }, [flush]);
  useEffect(() => () => { clearTimeout(timer.current); void flush(); }, [flush]);
  return { change, error, setError };
}

function Selected({ group }) {
  return <m.span layoutId={`nx-look-ring-${group}`} className="nx-look-ring" transition={SPRING.snappy} aria-hidden="true" />;
}

/**
 * A row of cards that behaves as one radio group: Tab reaches the chosen card,
 * arrow keys move and choose (radioGroupKeys), Space/Enter choose. The ring
 * around the chosen card slides to the next one on a spring.
 */
function RadioCards({ label, value, onChange, items, className, cardClass, group }) {
  const tabValue = items.some(item => item.value === value) ? value : items[0]?.value;
  return (
    <div role="radiogroup" aria-label={label} className={className} onKeyDown={radioGroupKeys}>
      {items.map(item => {
        const selected = item.value === value;
        return (
          <button key={item.value} type="button" role="radio" aria-checked={selected} aria-label={item.label} tabIndex={item.value === tabValue ? 0 : -1}
            className={cardClass} data-selected={selected || undefined} onClick={() => onChange(item.value)} {...item.props}>
            {selected ? <Selected group={group} /> : null}
            {item.content(selected)}
          </button>
        );
      })}
    </div>
  );
}

// Terminal brings its own type, which the default choice leaves as it is (nxLook.css).
const TERMINAL_TYPE = '"Geist Mono", ui-monospace, monospace';

function FontPicker({ theme, value, onChange }) {
  return (
    <RadioCards label="Typeface" value={value} onChange={onChange} className="nx-look-fonts" cardClass="nx-look-font" group="font"
      items={FONTS.map(font => (theme === "terminal" && font.id === FONTS[0].id ? { ...font, hint: "Geist Mono, as Terminal has it", text: TERMINAL_TYPE, display: TERMINAL_TYPE } : font)).map(font => ({
        value: font.id, label: `${font.label}: ${font.hint}`, props: { "data-nx-font-card": font.id },
        content: selected => <>
          <span className="nx-look-font-sample" style={{ fontFamily: font.display, fontWeight: font.displayWeight, letterSpacing: font.tracking }}>Ag</span>
          <span className="nx-look-font-name" style={{ fontFamily: font.text }}>{font.label}</span>
          <span className="nx-look-font-hint">{font.hint}</span>
          {selected ? <Check size={13} className="nx-look-check" aria-hidden="true" /> : null}
        </>,
      }))} />
  );
}

const THEME_TILE = { background: "var(--nx-bg)", backgroundImage: "var(--nx-ambient)" };

function BackgroundPicker({ theme, look, image, onChange, onUpload, uploading }) {
  const bg = look.background;
  const value = bg.kind === "preset" ? `preset:${bg.preset}` : bg.kind;
  const presets = PRESETS[theme] || PRESETS.dark;
  const pick = id => {
    if (id === "theme") onChange({ background: { kind: "theme" } });
    else if (id.startsWith("preset:")) onChange({ background: { kind: "preset", preset: id.slice(7) } });
    else if (id === "solid") onChange({ background: { kind: "solid", color: bg.color || SWATCHES[theme]?.[1] || "#13241b" } });
    else if (id === "image") { if (bg.image) onChange({ background: { kind: "image" } }); else onUpload(); }
  };
  const tile = (id, label, style, extra = null) => ({
    value: id, label,
    content: () => <><span className="nx-look-bg-swatch" style={style}>{extra}</span><span className="nx-look-bg-name">{label}</span></>,
  });
  const pictureStyle = image.url ? { backgroundImage: `url("${image.url}")`, backgroundSize: "cover", backgroundPosition: "center" } : { background: "var(--nx-raised-2)" };
  return (
    <RadioCards label="Background" value={value} onChange={pick} className="nx-look-bgs" cardClass="nx-look-bg" group="bg" items={[
      tile("theme", "Theme", THEME_TILE),
      ...presets.map(p => tile(`preset:${p.id}`, p.label, { background: p.css }, p.grain ? <span className="nx-look-bg-grain" style={{ backgroundImage: GRAIN }} /> : null)),
      tile("solid", "Colour", { background: bg.color || SWATCHES[theme]?.[1] }, <Palette size={15} aria-hidden="true" />),
      tile("image", bg.image ? "Your picture" : "Picture", pictureStyle,
        uploading ? <span className="nx-look-bg-busy">Saving…</span> : image.url ? null : <ImagePlus size={16} aria-hidden="true" />),
    ]} />
  );
}

/** A native range input (keyboard, screen readers and touch for free), styled like the rest. */
function LookSlider({ label, value, max, unit, onChange, min = 0 }) {
  const id = useId();
  return (
    <div className="nx-look-slider">
      <div className="nx-look-slider-head">
        <label htmlFor={id}>{label}</label>
        <output htmlFor={id}>{value}{unit}</output>
      </div>
      <input id={id} type="range" className="nx-look-range" min={0} max={max} step={1} value={value}
        style={{ "--fill": `${(value / max) * 100}%`, "--floor": `${(min / max) * 100}%` }}
        aria-valuetext={`${value}${unit}`} onChange={event => onChange(Math.max(min, Number(event.target.value)))} />
    </div>
  );
}

/** The person's two times. What is typed stays as typed (its first digit alone is already a time to the browser) and is
 *  saved when the pair is left or closed, if it is a day the PC accepts. */
function SunTimes({ sun, onSave }) {
  const [typed, setTyped] = useState(null);
  const [left, setLeft] = useState(false);
  const latest = useRef(null);
  const shown = typed || { sunrise: sun.sunrise, sunset: sun.sunset };
  const complete = [shown.sunrise, shown.sunset].every(time => Number.isFinite(toMinutes(time)));
  latest.current = typed && isDay(shown.sunrise, shown.sunset) ? () => onSave(shown) : null;
  useEffect(() => () => latest.current?.(), []);
  const leave = () => {
    setLeft(true);
    if (latest.current) { latest.current(); setTyped(null); } else if (!complete) setTyped(null); // an emptied time: the saved one again
  };
  const time = (field, label) => (
    <label className="nx-sun-time">{label}
      <input type="time" className="nx-input" value={shown[field]} step={60} aria-label={label} aria-describedby={left && typed ? "nx-sun-short" : undefined}
        onChange={event => { setLeft(false); setTyped({ ...shown, [field]: event.target.value }); }} onBlur={leave}
        onKeyDown={event => { if (event.key === "Enter") leave(); }} />
    </label>
  );
  return <>{time("sunrise", "Sunrise")}{time("sunset", "Sunset")}
    {left && typed ? <p id="nx-sun-short" className="nx-look-guard" role="alert">Sunset has to be at least four hours after sunrise.</p> : null}</>;
}

/** Follow the sun: offered only for themes with a natural day/night pair (nxThemeRegistry daypair). Off by default. */
export function SunSetting({ saver }) {
  const picked = useOs(state => state.theme);
  const { look } = useLookView();
  const pair = THEME_DAYPAIR[picked];
  if (!pair) return null;
  const sun = look.sun;
  const set = patch => saver.change({ sun: { ...sun, ...patch } });
  return (
    <Setting title="Follow the sun" line={SUN_HINTS[picked]} data-sun-row="follow" below={sun.follow ? (
      <div className="nx-sun-times"><SunTimes sun={sun} onSave={set} />
        {pair.option === "intoNight" ? <label className="nx-sun-time"><Switch label="Into the night" checked={sun.intoNight} onChange={intoNight => set({ intoNight })} />Then {THEME_LABELS[pair.night]}, an hour after sunset</label> : null}
      </div>
    ) : null}>
      <Switch label="Follow the sun" checked={sun.follow} onChange={follow => set({ follow })} />
    </Setting>
  );
}

const SUN_HINTS = {
  dark: "Forest by night, Morning by day.",
  light: "Morning by day, Forest by night.",
  sunset: "The horizon moves with the sun; add the night after it.",
  paper: "The paper warms and dims after sunset.",
};

export function TextSizeSetting() {
  const { look } = useLookView();
  const saver = useLookSaver();
  return (
    <Setting title="Text size" below={saver.error ? <SettingError error={saver.error} /> : null}>
      <Segmented label="Text size" value={look.textSize} onChange={textSize => saver.change({ textSize })} options={TEXT_SIZES.map(size => ({ value: size.id, label: size.label }))} />
    </Setting>
  );
}

export function TypefaceSetting({ saver }) {
  const { look, theme } = useLookView();
  return <Setting title="Typeface" below={<FontPicker theme={theme} value={look.font} onChange={font => saver.change({ font })} />} />;
}

export function BackgroundSetting({ saver }) {
  const { look, theme, background, image } = useLookView();
  const { change, setError } = saver;
  const [uploading, setUploading] = useState(false);
  const [refused, setRefused] = useState(""); // a picture that could not be used: said under the tiles, where it was chosen
  const fileInput = useRef(null);
  const bg = look.background;
  const onFile = async event => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true); setError(""); setRefused("");
    try {
      const id = await uploadBackground(file);
      change({ background: { kind: "image", image: id, dim: Math.max(bg.dim, 25), blur: bg.kind === "image" ? bg.blur : 8 } });
    } catch (failure) { setRefused(explainSettingsError(failure).message); }
    finally { setUploading(false); }
  };
  const guard = background.kind !== "theme" && background.raised
    ? `Dimmed to ${background.dim}% so text stays readable. You can dim more, not less.`
    : null;
  return (
    <Setting title="Background" below={<>
      <BackgroundPicker theme={theme} look={look} image={image} onChange={patch => { setRefused(""); change(patch); }} onUpload={() => fileInput.current?.click()} uploading={uploading} />
      <SettingError error={refused} />
      <input ref={fileInput} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={event => void onFile(event)} />
      {bg.kind === "solid" ? (
        <div className="nx-look-solid">
          <div className="nx-look-swatches" role="group" aria-label="Suggested colours">
            {(SWATCHES[theme] || []).map(color => (
              <button key={color} type="button" className={`nx-look-swatch${color === bg.color ? " is-on" : ""}`} style={{ background: color }}
                aria-label={`Colour ${color}`} aria-pressed={color === bg.color} onClick={() => change({ background: { color } })} />
            ))}
          </div>
          <label className="nx-look-color">
            <input type="color" value={bg.color || "#13241b"} onChange={event => change({ background: { color: event.target.value.toLowerCase() } }, 250)} />
            <span>Any colour</span>
            <code>{background.raised ? shownColor(theme, bg.color, background.dim) : bg.color}</code>
          </label>
        </div>
      ) : null}
      {bg.kind === "image" ? (
        <div className="nx-look-image">
          <Button size="sm" variant="outline" icon={ImagePlus} disabled={uploading} onClick={() => fileInput.current?.click()}>{uploading ? "Saving…" : "Choose another picture…"}</Button>
          <SettingError error={image.error} />
        </div>
      ) : null}
      {bg.kind !== "theme" ? (
        <div className="nx-look-sliders">
          <LookSlider label="Dim" value={background.dim} max={DIM_MAX} min={background.minDim} unit="%" onChange={dim => change({ background: { dim } }, 350)} />
          {bg.kind === "image" ? <LookSlider label="Blur" value={bg.blur} max={BLUR_MAX} unit=" px" onChange={blur => change({ background: { blur } }, 350)} /> : null}
        </div>
      ) : null}
      {guard ? <p className="nx-look-guard" role="status">{guard}</p> : null}
    </>} />
  );
}

/** The three together, for the tour's live example. */
export function LookControls() {
  const saver = useLookSaver();
  return <><TypefaceSetting saver={saver} /><TextSizeSetting /><BackgroundSetting saver={saver} /><SettingError error={saver.error} /></>;
}
