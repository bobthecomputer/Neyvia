import { useSyncExternalStore } from "react";
import { Lock } from "lucide-react";

import { Icon } from "./nxPrimitives.jsx";
import { guestSnapshot, subscribeGuest } from "./nxOwner.js";

/** True when somebody other than this PC's owner is signed in: they read the chats, and only the owner runs and changes things. */
export const useGuest = () => useSyncExternalStore(subscribeGuest, guestSnapshot, () => false);

/** The one line that stands where a control would be that cannot work for them. */
export const OwnerOnly = ({ children }) => <p className="nx-notice nx-owner-only" role="note"><Icon as={Lock} size={15} /><span>{children}</span></p>;
