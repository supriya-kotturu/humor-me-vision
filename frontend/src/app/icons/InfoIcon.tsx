// Icons live here, one component per file. A component, not an .svg file, so it takes the text colour around it.
export default function InfoIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      {/* 1px at any size, like the border of the button it sits in */}
      <circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" strokeWidth="1" vectorEffect="non-scaling-stroke" />
      <circle cx="8" cy="5" r="0.8" fill="currentColor" />
      <path d="M8 7.4v3.8" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
    </svg>
  );
}
