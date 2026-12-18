import { useId, type PointerEvent } from "react";

export function Whale() {
  const id = useId();
  return <svg className="tide-whale" viewBox="0 0 130 99" aria-hidden="true">
    <defs>
      <linearGradient id={id} x2=".25" y2="1">
        <stop stopColor="#83edff"/><stop offset=".51" stopColor="#439cf5"/><stop offset="1" stopColor="#4660d7"/>
      </linearGradient>
    </defs>
    <g fill="#46c9f0">
      <path d="M51 24Q43 10 35 13C23 17 24 2 35 5Q47 6 51 24M54 23Q54 9 64 5C75 1 77 14 68 13Q59 12 54 23"/>
      <circle cx="21" cy="17" r="3"/>
    </g>
    <path fill={`url(#${id})`} stroke="#fff" strokeWidth="2.6" d="M6 62C6 15 70 5 87 48Q99 72 109 50C94 45 99 27 99 27Q111 27 114 39Q120 31 128 33Q130 50 118 52C108 108 5 111 6 62Z"/>
    <path d="M9 69Q34 57 62 72T107 69C87 99 20 103 9 69" fill="#e0faff"/>
    <path d="M18 47Q23 35 38 32" stroke="#fff" opacity=".72" fill="none" strokeWidth="5" strokeLinecap="round"/>
    <path d="M69 64C83 59 93 76 80 78Q71 78 69 64" fill="#3978df"/>
    <g fill="#193558" className="whale-eyes">
      <ellipse cx="25" cy="55" rx="4" ry="5"/><ellipse cx="55" cy="55" rx="4" ry="5"/>
      <circle fill="white" cx="26" cy="53" r="1.4"/><circle fill="white" cx="56" cy="53" r="1.4"/>
    </g>
    <path d="M36 59q4 6 9 0" stroke="#193558" strokeWidth="2.5" fill="none" strokeLinecap="round"/>
    <path d="M17 61h5m37 0h5" stroke="#ffaca5" strokeWidth="5" strokeLinecap="round"/>
  </svg>;
}

export function Waves() {
  return <div className="tide-waves" aria-hidden="true">
    {[0,1,2].map(layer => <svg key={layer} viewBox="0 0 1200 100" preserveAspectRatio="none">
      <path d="M0 42 Q75 4 150 42 T300 42 T450 42 T600 42 T750 42 T900 42 T1050 42 T1200 42 V105 H0Z"/>
    </svg>)}
  </div>;
}

export function TideScene() {
  return <div className="tide-scene" aria-hidden="true">
    <div className="tide-sun"/><Whale/>
    <Waves/>
    <i/><i/><i/>
  </div>;
}

export function ripple(event: PointerEvent<HTMLElement>) {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const scene = event.currentTarget.querySelector<HTMLElement>(".tide-waves");
  if (!scene) return;
  const { left, width } = event.currentTarget.getBoundingClientRect();
  const tilt = 4 * ((event.clientX - left) / width - .5);
  scene.animate([{ transform: `translateY(-9px) rotate(${tilt}deg)` }, { transform: "translateY(4px)" },
    { transform: "translateY(-2px)" }, { transform: "none" }], { duration: 780, easing: "ease-out" });
}
