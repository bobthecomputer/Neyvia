import { useEffect, useRef } from "react";

// Notification links target a particular request, not whichever question happens to be last.
export function useQuestionTarget(requestId) {
  const target = useRef(null);
  useEffect(() => {
    const focus = () => {
      const query = new URLSearchParams(location.search);
      if (query.get("requestId") !== requestId) return;
      target.current?.scrollIntoView({ block: "center" });
      target.current?.focus({ preventScroll: true });
    };
    focus();
    window.addEventListener("popstate", focus);
    return () => window.removeEventListener("popstate", focus);
  }, [requestId]);
  return target;
}
