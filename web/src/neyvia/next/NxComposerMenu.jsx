import { Headphones, Paperclip, Plus, Workflow, Wrench } from "lucide-react";
import { Menu } from "./NxPage.jsx";

/** The message box's Add: what goes with this message, or another way to send it. What belongs to the whole chat is in
 *  the Chat menu (summarize, continue in a new chat, devices) and in its settings (rewriting, what chats show). */
export function PlusMenu({ imagesUnavailable, disabled, onOpenTools, onAttach, onTalk = null, onOrchestrate = null, extraActions = [] }) {
  return <Menu text="Add" icon={Plus} size="sm" label="Add to this message" placement="top-start" width={264} aria-label="Add files or more chat options" className="nx-plus" items={[
    { label: "Attach files or images", icon: Paperclip, disabled, onSelect: onAttach,
      hint: imagesUnavailable ? `Files up to 25 MB. Images: ${imagesUnavailable}` : "From this device, up to 25 MB. You can also paste, or drop them on the box." },
    onTalk && { label: "Voice chat", icon: Headphones, disabled, hint: "Sends when you pause and reads the reply aloud. Speak only writes your words in the box.", onSelect: onTalk },
    "-",
    onOrchestrate && { label: "Split this between agents", icon: Workflow, hint: "Plan the work here and hand parts of it to other agents. Their progress and results stay in this chat.", onSelect: onOrchestrate },
    ...extraActions.map(action => ({ label: action.label, icon: action.icon || Workflow, hint: action.description, disabled: action.disabled, onSelect: action.run })),
    { label: "Run a tool yourself", icon: Wrench, hint: "Pick one of Neyvia's tools and see what it will do before it runs.", onSelect: onOpenTools },
  ]} />;
}
