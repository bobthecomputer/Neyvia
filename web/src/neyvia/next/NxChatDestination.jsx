import { useEffect, useState } from "react";
import { NxFolderPicker } from "./NxFolderPicker.jsx";
import { RunSetting } from "./NxRunChip.jsx";
import { folderName, recentFolders } from "./nxNewChatFolders.js";
import { callNx } from "./nxApi.js";
import { isOtherPc, loadList, useNx } from "./nxStore.js";
import { os } from "./nxOsStore.js";
import { noticeWords } from "./nxErrorModel.js";

/** The chat's folder, named once: on the message box, as before the first message; on a phone, in its settings menu.
 *  A new choice changes this conversation's next turns. */
export function ChatDestination({ session, run, menu = false }) {
  const sessions = useNx(state => state.sessions);
  const [state, setState] = useState({ busy: false, error: "", path: null, private: null });
  useEffect(() => { setState(current => ({ ...current, path: null, private: null })); }, [session?.cwd]);
  const privateHome = state.private ?? (session?.noProject || /[\\/]\.neyvia[\\/]chats[\\/][a-f0-9]{24}$/i.test(session?.cwd || ""));
  const path = state.path || session?.cwd || run?.workspaceRoot;
  if (!session?.id || !path) return null;
  if (isOtherPc(session)) {
    const name = privateHome ? "No folder" : folderName(path);
    const computer = session.pc?.name || "the other computer";
    return menu ? <RunSetting name={`Folder on ${computer}`}><span>{name}</span></RunSetting>
      : <span className="nx-linked-folder" title={path}>{name} on {computer}</span>;
  }
  const change = async folder => {
    setState(current => ({ ...current, busy: true, error: "" }));
    try {
      const result = await callNx("connected_session_folder_command", { id: session.id, path: folder?.path || null });
      setState({ busy: false, error: "", path: result.path, private: result.private });
      void loadList({ fresh: true });
    } catch (error) {
      const message = error?.message || "The folder did not change.";
      setState(current => ({ ...current, busy: false, error: message }));
      if (!menu) os.notify({ level: "error", message });
    }
  };
  const picker = <NxFolderPicker compact value={privateHome ? null : { path, name: folderName(path) }} recent={recentFolders(sessions)} status={state.busy ? "checking" : "ready"}
      noneLabel="No folder" noneHint="Next messages use private chat files. Existing files stay where they are."
      reason={!state.path && run?.folderRoute?.path === path ? run.folderRoute.reason : ""}
      onNone={() => { if (!state.busy) void change(null); }} onChange={folder => { if (!state.busy) void change(folder); }} />;
  return !menu ? picker : <RunSetting name="Folder">
    {picker}
    {state.error ? <p role="alert" className="nx-run-setting-error">{noticeWords(state.error)}</p>
      : <p className="nx-run-setting-note">{state.path ? "Next messages run here. Existing files stay where they are." : !state.path && run?.folderRoute?.path === path && run?.folderRoute?.reason || "Where this chat's agent reads and changes files."}</p>}
  </RunSetting>;
}
