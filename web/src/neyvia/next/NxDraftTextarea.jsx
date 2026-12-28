import { useLayoutEffect } from "react";

// A status update can render between the browser inserting text and React
// handling the input event. Reapplying the last value on every render erases
// that edit. Sync only a changed draft (dictation, switching chats, sending).
export function DraftTextarea({ inputRef, value, ...props }) {
  useLayoutEffect(() => {
    const field = inputRef.current;
    if (field && field.value !== value) field.value = value;
  }, [inputRef, value]);
  return <textarea {...props} ref={inputRef} defaultValue={value} />;
}
