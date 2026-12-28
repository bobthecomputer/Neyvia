import { Section } from "./NxPage.jsx";
import { SettingLink } from "./NxSettingsKit.jsx";
import { AwayApprovalsSetting, BrowsingSetting, LocalOnlySetting, OtherCompanySetting } from "./NxSettingsParts.jsx";
import { pcSystem } from "./nxMachine.js";
import { WithoutAskingSetting } from "./NxWithoutAsking.jsx";
import { PermissionScopes } from "./NxPermissionScopes.jsx";
import { os } from "./nxOsStore.js";
import { AgentStartsSetting } from "./NxAgentStarts.jsx";
import { NewChatPermissions } from "./NxSettingsBasics.jsx";
import { TrustedFoldersSetting } from "./NxTrustedFolders.jsx";

/** Privacy: what leaves this PC, and what agents may do on their own. */
export function PrivacyGroup() {
  // The vault leans on Windows' own account protection; elsewhere the browser says the same (NxBrowserVault).
  const vault = ["windows", ""].includes(pcSystem());
  return (
    <>
      <Section><LocalOnlySetting /><OtherCompanySetting /><BrowsingSetting />
        <SettingLink id="nx-set-passwords" title="Saved passwords" line={vault ? "Bring them in from another browser. Agents can sign in with any of them and never see the password." : "They work on Windows only for now."} onOpen={() => os.openApp("browser", "", `neyvia:passwords#${Date.now()}`)} />
      </Section>
      {/* One place for everything that decides whether a chat stops to ask. */}
      <NewChatPermissions />
      <Section title="Without asking"><TrustedFoldersSetting /><AgentStartsSetting /><WithoutAskingSetting /><AwayApprovalsSetting /><PermissionScopes /></Section>
    </>
  );
}
