import { useId } from "react";

// The first Neyvia mark, the mountain road under the north star (src-tauri/icons/neyvia-icon.svg until
// 2 Oct 2026), redrawn for the North Star theme: the same mountains, road and star, now with a night
// sky that deepens toward the foot, a gold halo round the star and a road that catches its light.
// ProviderMark draws it in place of the sun tree for Neyvia's own id while the theme is North Star.
export function NorthStarMark({ size = 26, title, className, ...rest }) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const sky = `nsk${uid}`, glow = `nsg${uid}`, road = `nsr${uid}`, peak = `nsp${uid}`;
  return (
    <svg width={size} height={size} viewBox="0 0 512 512" className={className} role={title ? "img" : undefined}
      aria-label={title || undefined} aria-hidden={title ? undefined : "true"} focusable="false" {...rest}>
      <defs>
        <linearGradient id={sky} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#0a2152" />
          <stop offset="1" stopColor="#020b22" />
        </linearGradient>
        <radialGradient id={glow} cx="256" cy="102" r="150" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#f5c451" stopOpacity="0.42" />
          <stop offset="0.5" stopColor="#f5b94c" stopOpacity="0.1" />
          <stop offset="1" stopColor="#f5b94c" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={road} x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopColor="#ffffff" />
          <stop offset="1" stopColor="#d8e6ff" />
        </linearGradient>
        <linearGradient id={peak} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#2a72ee" />
          <stop offset="1" stopColor="#1a4fbf" />
        </linearGradient>
      </defs>
      <rect width="512" height="512" rx="112" fill={`url(#${sky})`} />
      <circle cx="256" cy="102" r="150" fill={`url(#${glow})`} />
      <path d="M38 386 147 151l100 166-57 74H55Z" fill="#0d3180" />
      <path d="m474 386-109-235-100 166 57 74h135Z" fill="#1544a6" />
      <path d="m76 365 71-176 25 115-43 70Z" fill={`url(#${peak})`} opacity=".9" />
      <path d="m436 365-71-176-25 115 43 70Z" fill={`url(#${peak})`} opacity=".82" />
      <path d="M161 482c23-79 111-81 97-159-10-53-61-61-29-130-18 89 66 86 69 150 4 72-59 88-65 139Z" fill="#2f78ff" />
      <path d="M190 482c25-72 91-77 85-139-5-49-50-66-40-120 4 58 60 65 60 122 0 72-52 89-57 137Z" fill={`url(#${road})`} />
      <path d="m256 30 16 55 55 16-55 16-16 55-16-55-55-16 55-16Z" fill="#f5c451" />
      <circle cx="256" cy="101" r="13" fill="#fff6d8" />
    </svg>
  );
}
