import { useEffect, useRef, useState } from 'react';

/*
 * Text Reveal – a text effect, in a single self-contained file, from affectUI (MIT).
 * When the text scrolls into view it arrives piece by piece – word by word or letter by letter –
 * each piece fading in out of a soft blur while it rises a little, one after another.
 * Screen readers get the whole sentence at once; the moving pieces are hidden from them.
 * Font, size and color come from the parent.
 */

/** Letters as people see them – a family emoji or a Thai syllable with its marks stays one piece */
const segmenter = typeof Intl !== 'undefined' && 'Segmenter' in Intl
  ? new Intl.Segmenter(undefined, { granularity: 'grapheme' })
  : null;
const graphemes = s => (segmenter ? Array.from(segmenter.segment(s), x => x.segment) : Array.from(s));

export function TextReveal({
  text,
  by = 'word',
  stagger = 40,
  delay = 0,
  duration = 700,
  once = true,
  className,
  ...rest
}) {
  const Tag = rest.as || 'p';
  const ref = useRef(null);
  const [shown, setShown] = useState(false);

  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === 'undefined') {
      setShown(true);
      return undefined;
    }
    const io = new IntersectionObserver(
      entries => {
        for (const e of entries) {
          if (e.isIntersecting) {
            setShown(true);
            if (once) io.disconnect();
          } else if (!once) {
            setShown(false);
          }
        }
      },
      // From the first visible pixel – a long paragraph taller than the screen would never reach 30%
      { threshold: 0 },
    );
    io.observe(el);
    // A throttled or occluded tab may never fire the observer. Show the text anyway
    // after a short wait, so a heading can never stay invisible.
    const fallback = window.setTimeout(() => setShown(true), 900);
    return () => {
      io.disconnect();
      window.clearTimeout(fallback);
    };
  }, [once]);

  // Words and the whitespace between them; whitespace stays plain text so lines wrap normally
  let i = 0;
  const parts = text.split(/(\s+)/).map((part, k) => {
    if (part === '') return null;
    if (/^\s+$/.test(part)) return part;
    if (by === 'word') {
      return (
        <span key={k} className="ui-trv__p" style={{ '--ui-trv-i': i++ }}>
          {part}
        </span>
      );
    }
    // Letter by letter: the letters of a word sit in one unbreakable group
    return (
      <span key={k} className="ui-trv__w">
        {graphemes(part).map((ch, c) => (
          <span key={c} className="ui-trv__p" style={{ '--ui-trv-i': i++ }}>
            {ch}
          </span>
        ))}
      </span>
    );
  });

  return (
    <Tag
      ref={ref}
      className={['ui-trv', className].filter(Boolean).join(' ')}
      data-shown={shown ? '' : undefined}
      style={{
        '--ui-trv-stagger': `${stagger}ms`,
        '--ui-trv-delay': `${delay}ms`,
        '--ui-trv-duration': `${duration}ms`,
      }}
    >
      <style href="ui-text-reveal" precedence="default">
        {css}
      </style>
      <span className="ui-trv__sr">{text}</span>
      <span aria-hidden="true">{parts}</span>
    </Tag>
  );
}

const css = /* css */ `
.ui-trv {
  --ui-trv-blur: 8px;
  --ui-trv-rise: 0.35em;
  --ui-trv-ease: cubic-bezier(0.2, 0.7, 0.2, 1);
}
.ui-trv__sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
  border: 0;
}
.ui-trv__w {
  display: inline-block;
  max-width: 100%;
  white-space: nowrap;
}
.ui-trv__p, .ui-trv__w { overflow-wrap: anywhere; }
.ui-trv__w:has(> .ui-trv__p) { white-space: normal; }
.ui-trv__p {
  display: inline-block;
  opacity: 0;
  filter: blur(var(--ui-trv-blur));
  transform: translateY(var(--ui-trv-rise));
  will-change: opacity, filter, transform;
}
.ui-trv[data-shown] .ui-trv__p {
  animation: ui-trv-in var(--ui-trv-duration) var(--ui-trv-ease) both;
  animation-delay: calc(var(--ui-trv-delay) + var(--ui-trv-i) * var(--ui-trv-stagger));
}
@keyframes ui-trv-in {
  from {
    opacity: 0;
    filter: blur(var(--ui-trv-blur));
    transform: translateY(var(--ui-trv-rise));
  }
  to {
    opacity: 1;
    filter: blur(0);
    transform: none;
  }
}

/* Reduced motion: the text is simply there */
@media (prefers-reduced-motion: reduce) {
  .ui-trv .ui-trv__p,
  .ui-trv[data-shown] .ui-trv__p {
    opacity: 1;
    filter: none;
    transform: none;
    animation: none;
  }
}

/* Dark mode: follows a .dark class or data-theme="dark" on any ancestor, e.g. <html>.
   The text takes its color from the parent, so only the blur softens a touch on dark backgrounds */
:where(.dark, [data-theme="dark"]) .ui-trv {
  --ui-trv-blur: 6px;
}
`;

export default TextReveal;
