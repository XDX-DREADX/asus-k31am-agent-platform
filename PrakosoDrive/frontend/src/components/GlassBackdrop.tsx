import React from 'react';

export const GlassBackdrop: React.FC = () => (
  <div
    aria-hidden="true"
    className="fixed inset-0 pointer-events-none z-0 overflow-hidden select-none"
  >
    <svg
      className="w-full h-full text-light-primary dark:text-dark-primary opacity-[0.028] dark:opacity-[0.04]"
      xmlns="http://www.w3.org/2000/svg"
    >
      <defs>
        <pattern
          id="prakoso-doodle-pattern"
          width="320"
          height="320"
          patternUnits="userSpaceOnUse"
          patternTransform="scale(0.65)"
        >
          <g fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
            <g transform="translate(18, 22) rotate(-8)">
              <path d="M6 18h18a7 7 0 0 0 1-13.9A9 9 0 0 0 10 2a6 6 0 0 0-4 16z" />
            </g>
            <g transform="translate(102, 18) rotate(6)">
              <path d="M2 4h8l3 4h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z" />
            </g>
            <g transform="translate(188, 28) rotate(14)">
              <path d="M10 0l2.5 5 5.5.8-4 3.9.9 5.5-4.9-2.6-4.9 2.6.9-5.5-4-3.9 5.5-.8z" />
            </g>
            <g transform="translate(262, 20) rotate(-12)">
              <path d="M2 12l18-7-7 18-3-8-8-3zM20 5l-10 10" />
            </g>
            <g transform="translate(48, 108) rotate(10)">
              <path d="M8 0c0 4 2 6 6 6-4 0-6 2-6 6 0-4-2-6-6-6 4 0 6-2 6-6z" />
            </g>
            <g transform="translate(140, 112) rotate(-10)">
              <path d="M2 12l18-7-7 18-3-8-8-3zM20 5l-10 10" />
            </g>
            <g transform="translate(228, 102) rotate(8)">
              <path d="M6 16h12a5 5 0 0 0 .7-9.9A6.5 6.5 0 0 0 9 4a4.5 4.5 0 0 0-3 12z" />
            </g>
            <g transform="translate(24, 198) rotate(7)">
              <path d="M2 4h8l3 4h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z" />
            </g>
            <g transform="translate(198, 195) rotate(11)">
              <path d="M8 0c0 4 2 6 6 6-4 0-6 2-6 6 0-4-2-6-6-6 4 0 6-2 6-6z" />
            </g>
            <g transform="translate(60, 276) rotate(-9)">
              <path d="M6 16h12a5 5 0 0 0 .7-9.9A6.5 6.5 0 0 0 9 4a4.5 4.5 0 0 0-3 12z" />
            </g>
          </g>
        </pattern>
      </defs>
      <rect width="100%" height="100%" fill="url(#prakoso-doodle-pattern)" />
    </svg>
  </div>
);
