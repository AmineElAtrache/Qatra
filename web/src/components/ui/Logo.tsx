export default function Logo({ size = 26 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 36 42" aria-hidden="true">
      <path d="M18 3C14 10 3 20 3 26a15 14 0 0 0 30 0C33 20 22 10 18 3Z" stroke="currentColor" strokeWidth="3.6" fill="none" />
      <path d="M15 35C10 23 24 24 24 16c8 12 2 20-9 19Z" fill="#69af50" />
      <path d="M14 35C5 33 6 25 10 22c0 5 5 6 4 13Z" fill="#ff8614" />
    </svg>
  );
}
