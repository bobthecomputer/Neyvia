import { NxReading } from "./NxReading.jsx";
import { useMemo, useRef, useState } from "react";
import { Bell, Folder, Gauge, GripVertical, Loader, Moon, Plus, Scaling, Sprout } from "lucide-react";
import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors } from "@dnd-kit/core";
import { SortableContext, rectSortingStrategy, sortableKeyboardCoordinates, useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";

import "./nxHome.css";

import { ago, Button, CloseButton, Icon, IconButton, StatusDot } from "./nxPrimitives.jsx";
import { os, useOs } from "./nxOsStore.js";
import { WIDGETS, addWidget, cycleWidgetSize, hiddenWidgets, moveWidget, nudgeWidget, removeWidget, sizeLabel } from "./nxLayoutModel.js";
import { placeSession } from "./nxSidebarModel.js";
import { useNightShift } from "./nxNightShiftApi.js";
import { morning } from "./nxNightShiftModel.js";
import { MorningCard } from "./NxNightShiftParts.jsx";
import { NxNightRecap } from "./NxNightRecap.jsx";

// The home dashboard under the composer (07 §R1 "3 continue cards and the
// Night Shift card"), as widgets the user arranges like a phone home screen:
// press and hold (or Arrange) to wiggle them, drag to reorder, cycle S/M/L,
// remove and add back. Every widget reads real state; when there's nothing to
// show it says so instead of inventing activity.

const ICONS = { continue: Sprout, needs: Bell, running: Loader, nightshift: Moon, projects: Folder, usage: Gauge };
const LIMIT = { s: 2, m: 4, l: 6 };
const HOLD_MS = 550;

function Empty({ children }) {
  return <p className="nx-widget-empty">{children}</p>;
}

const NS_TONE = { running: "live", blocked: "red", waiting: "idle", done: "green" };
/** Night Shift on Home (07 R7.1): the morning card from the measured summary, one click from the board. */
function NightShiftBody({ size, onOpenChat, onRecap }) {
  const tasks = useOs(state => state.nightshift);
  const { summary } = useNightShift(true);
  const card = useMemo(() => morning(summary), [summary]);
  const list = Object.values(tasks).filter(task => !task.missionId);
  const open = (
    <span className="nx-widget-links">
      <button type="button" className="nx-link nx-widget-more" onClick={() => os.showPane("mission", "nightshift")}>Open the list</button>
      {onRecap ? <button type="button" className="nx-link nx-widget-more" onClick={onRecap} title="What ran while you were away, with its receipts">Work report</button> : null}
    </span>
  );
  if (!list.length && (!card || card.empty)) return <><Empty>No tasks yet. Hand off work now or tonight; results and evidence appear here.</Empty>{open}</>;
  if (size !== "s" && card) return <><MorningCard data={card} onOpenChat={onOpenChat} />{open}</>;
  const count = status => list.filter(task => task.status === status).length;
  return (
    <>
      <div className="nx-wstats">
        <span><strong>{count("done")}</strong> done</span>
        <span><strong>{count("running")}</strong> running</span>
        <span className={count("blocked") ? "is-red" : ""}><strong>{count("blocked")}</strong> blocked</span>
      </div>
      {list.some(task => task.status === "running") ? (
        <div className="nx-wlist">
          {list.filter(task => task.status === "running").slice(0, 1).map(task => (
            <div key={task.id} className="nx-wline is-static">
              <StatusDot tone={NS_TONE[task.status]} pulse />
              <span className="nx-wline-title">{task.title || task.id}</span>
              <span className="nx-wline-meta">running</span>
            </div>
          ))}
        </div>
      ) : null}
      {open}
    </>
  );
}

function ProjectsBody({ rows, size, onOpenChat, onNewChat }) {
  const projects = useMemo(() => {
    const found = new Map();
    for (const row of rows) {
      const place = placeSession(row);
      if (place.group !== "project") continue;
      const known = found.get(place.project) || { name: place.project, path: place.path, count: 0, latest: row };
      known.count += 1;
      if (String(row.updated_at || "") > String(known.latest.updated_at || "")) known.latest = row;
      found.set(place.project, known);
    }
    return [...found.values()].sort((a, b) => String(b.latest.updated_at || "").localeCompare(String(a.latest.updated_at || "")));
  }, [rows]);
  if (!projects.length) return <Empty>Chats started in a folder group into projects here.</Empty>;
  return (
    <div className="nx-wlist">
      {projects.slice(0, LIMIT[size]).map(project => (
        <div key={project.name} className="nx-wproject">
          <button type="button" className="nx-wline" data-nx-morph="chat" onClick={() => onOpenChat(project.latest.id)} title={project.path || project.name}>
            <Icon as={Folder} size={14} />
            <span className="nx-wline-title">{project.name}</span>
            <span className="nx-wline-meta">{project.count} chat{project.count === 1 ? "" : "s"} · {ago(project.latest.updated_at)}</span>
          </button>
          {project.path ? <IconButton icon={Plus} size="sm" label={`New chat in ${project.name}`} onClick={() => onNewChat({ folder: { path: project.path, name: project.name } })} /> : null}
        </div>
      ))}
    </div>
  );
}

function UsageBody() {
  const indicators = useOs(state => state.indicators);
  const usage = indicators.usage;
  const gpu = indicators.gpu;
  if (!usage && !gpu) return <Empty>No usage reported yet. The latest run's new and cached tokens show here.</Empty>;
  return (
    <div className="nx-wusage">
      {usage ? (
        <NxReading as="div" reading={usage} source="usage">
          <strong>{Number.isFinite(usage.used) ? usage.used.toLocaleString() : "—"}</strong>
          <span>{Number.isFinite(usage.cached) ? "new tokens in the latest run" : "tokens in the latest run"}</span>
          {Number.isFinite(usage.cached) && usage.cached > 0 ? <span className="nx-wusage-cached">{usage.cached.toLocaleString()} cached, re-read from the provider's cache</span> : null}
        </NxReading>
      ) : null}
      {gpu ? <NxReading reading={gpu} source="health" className="nx-wusage-gpu">GPU {gpu.busy ? `busy${Number.isFinite(gpu.percent) ? ` ${gpu.percent}%` : ""}` : "idle"}</NxReading> : null}
    </div>
  );
}

function WidgetCard({ widget, arranging, children }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: widget.id, disabled: !arranging });
  const hold = useRef(null);
  const meta = WIDGETS[widget.id];
  const cancelHold = () => { if (hold.current) { clearTimeout(hold.current.timer); hold.current = null; } };
  // Press and hold anywhere on a widget to start arranging, like a phone home screen.
  const holdHandlers = arranging ? {} : {
    onPointerDown: event => {
      if (event.button !== 0) return;
      hold.current = { x: event.clientX, y: event.clientY, timer: setTimeout(() => { hold.current = null; navigator.vibrate?.(8); os.arrange(true); }, HOLD_MS) };
    },
    onPointerMove: event => { if (hold.current && Math.hypot(event.clientX - hold.current.x, event.clientY - hold.current.y) > 6) cancelHold(); },
    onPointerUp: cancelHold, onPointerLeave: cancelHold, onPointerCancel: cancelHold,
  };
  return (
    <section ref={setNodeRef} aria-label={meta.title}
      className={`nx-widget is-${widget.size}${arranging ? " is-arranging" : ""}${isDragging ? " is-dragging" : ""}`}
      style={{ transform: CSS.Translate.toString(transform), transition }} {...holdHandlers}>
      <header className="nx-widget-head">
        {arranging ? (
          <button type="button" className="nx-widget-grip" {...attributes} {...listeners} aria-label={`Move ${meta.title}`} aria-roledescription="movable widget">
            <Icon as={GripVertical} size={14} />
          </button>
        ) : <Icon as={ICONS[widget.id]} size={14} className="nx-widget-icon" />}
        <h2>{meta.title}</h2>
        {arranging ? (
          <span className="nx-widget-tools">
            {meta.sizes.length > 1 ? (
              <button type="button" className="nx-widget-size" onClick={() => os.updateLayout(layout => cycleWidgetSize(layout, widget.id))}
                aria-label={`Size: ${sizeLabel(widget.size)}. Change size of ${meta.title}`} title="Change size">
                <Icon as={Scaling} size={12} />{widget.size.toUpperCase()}
              </button>
            ) : null}
            <CloseButton size="sm" label={`Remove ${meta.title}`} onClick={() => os.updateLayout(layout => removeWidget(layout, widget.id))} />
          </span>
        ) : null}
      </header>
      <div className="nx-widget-body" inert={arranging || undefined}>{children}</div>
    </section>
  );
}

function AddWidget() {
  const layout = useOs(state => state.layout);
  const hidden = hiddenWidgets(layout).filter(id => !OWN_ROWS.has(id));
  if (!hidden.length) return null;
  return (
    <section className="nx-widget nx-widget-add is-s" aria-label="Add a widget">
      <header className="nx-widget-head"><Icon as={Plus} size={14} className="nx-widget-icon" /><h2>Add a widget</h2></header>
      <div className="nx-widget-add-list">
        {hidden.map(id => (
          <button key={id} type="button" className="nx-wline" onClick={() => os.updateLayout(current => addWidget(current, id))}>
            <Icon as={ICONS[id]} size={14} /><span className="nx-wline-title">{WIDGETS[id].title}</span><Icon as={Plus} size={13} />
          </button>
        ))}
      </div>
    </section>
  );
}

/** Work on its own, usage and projects, arranged as you like. The chats themselves are Home's own rows, so the old Continue,
 *  Needs you and Running widgets are not drawn any more; a saved layout that still names them keeps working. */
export const OWN_ROWS = new Set(["continue", "needs", "running"]);
export const homeWidgets = layout => layout.widgets.filter(widget => !OWN_ROWS.has(widget.id));

export function NxHomeWidgets({ rows, onOpenChat, onNewChat }) {
  const layout = useOs(state => state.layout);
  const arranging = useOs(state => state.arranging);
  const [recap, setRecap] = useState(false); // the Night Shift widget can bring the recap back after "Got it"
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const visible = useMemo(() => rows.filter(row => !row.archived), [rows]);
  const widgets = homeWidgets(layout);
  const body = widget => widget.id === "nightshift" ? <NightShiftBody size={widget.size} onOpenChat={onOpenChat} onRecap={() => setRecap(true)} />
    : widget.id === "projects" ? <ProjectsBody rows={visible} size={widget.size} onOpenChat={onOpenChat} onNewChat={onNewChat} />
    : widget.id === "usage" ? <UsageBody /> : null;

  return (
    <div className={`nx-home${arranging ? " is-arranging" : ""}`}>
      {recap ? <NxNightRecap onOpenChat={onOpenChat} force onClose={() => setRecap(false)} /> : null}
      <div className="nx-home-head">
        <Button size="sm" onClick={() => os.arrange()} aria-pressed={arranging}>{arranging ? "Done" : "Customize"}</Button>
      </div>
      <DndContext sensors={sensors} collisionDetection={closestCenter}
        onDragEnd={({ active, over }) => { if (over && active.id !== over.id) os.updateLayout(current => {
          const delta = current.widgets.findIndex(widget => widget.id === over.id) - current.widgets.findIndex(widget => widget.id === active.id);
          return Math.abs(delta) === 1 ? nudgeWidget(current, active.id, delta) : moveWidget(current, active.id, over.id);
        }); }}>
        <SortableContext items={widgets.map(widget => widget.id)} strategy={rectSortingStrategy}>
          <div className="nx-widgets">
            {widgets.map(widget => <WidgetCard key={widget.id} widget={widget} arranging={arranging}>{body(widget)}</WidgetCard>)}
            {arranging ? <AddWidget /> : null}
          </div>
        </SortableContext>
      </DndContext>
    </div>
  );
}
