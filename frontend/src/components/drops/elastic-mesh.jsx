// MIT License, Copyright (c) 2026 HorizonX. The full text is at the top of elastic-mesh.engine.js.
import { useEffect, useRef } from 'react';
import { createElasticMesh } from './elastic-mesh.engine.js';

const DEFAULTS = {
  borderRadius: 30, color1: '#4f46e5', color2: '#0ea5e9', highlight: '#ffffff',
  gridDensity: 20, gridOpacity: 0.28, gridColor: '#ffffff',
  stiffness: 0.05, damping: 0.2, grabRadius: 0.6, pull: 0.4, wobble: 5,
  tilt: 14, shading: 0.5, resolution: 32,
};

const clamp = (value, min, max, fallback) =>
  (typeof value === 'number' && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : fallback);

// Same rule as the editor: site-relative paths, http(s), blob: and base64 image data only.
const safeImage = value => {
  const source = String(value ?? '').trim();
  return /^\/(?!\/)/.test(source) || /^https?:\/\//i.test(source) || /^blob:/i.test(source) ||
    /^data:image\/(png|jpe?g|webp|gif|avif);base64,/i.test(source) ? source : '';
};

function toConfig(props) {
  return {
    image: safeImage(props.image),
    borderRadius: clamp(props.borderRadius, 0, 100, DEFAULTS.borderRadius),
    color1: props.color1 ?? DEFAULTS.color1,
    color2: props.color2 ?? DEFAULTS.color2,
    highlight: props.highlight ?? DEFAULTS.highlight,
    showGrid: props.showGrid ?? false,
    gridDensity: clamp(props.gridDensity, 4, 48, DEFAULTS.gridDensity),
    gridOpacity: clamp(props.gridOpacity, 0, 1, DEFAULTS.gridOpacity),
    gridColor: props.gridColor ?? DEFAULTS.gridColor,
    stiffness: clamp(props.stiffness, 0.02, 0.2, DEFAULTS.stiffness),
    damping: clamp(props.damping, 0.05, 0.9, DEFAULTS.damping),
    grabRadius: clamp(props.grabRadius, 0.1, 1, DEFAULTS.grabRadius),
    pull: clamp(props.pull, 0, 1, DEFAULTS.pull),
    wobble: clamp(props.wobble, 0, 10, DEFAULTS.wobble),
    tilt: clamp(props.tilt, -30, 30, DEFAULTS.tilt),
    shading: clamp(props.shading, 0, 1, DEFAULTS.shading),
    resolution: Math.round(clamp(props.resolution, 12, 48, DEFAULTS.resolution)),
    interaction: props.interaction ?? 'hover',
    enabled: !props.disabled,
  };
}

const CSS = `
.elm-viewport{position:relative;box-sizing:border-box;width:100%;height:100%;min-width:0;min-height:0;isolation:isolate;touch-action:pan-y;outline:none;cursor:crosshair}
.elm-viewport[data-interaction="drag"]{touch-action:none;cursor:grab}
.elm-viewport[data-grabbing="true"]{cursor:grabbing}
.elm-viewport:focus-visible{outline:2px solid #a7a7a7;outline-offset:-4px;border-radius:12px}
.elm-viewport canvas{display:block;width:100%;height:100%}
.elm-status{position:absolute;inset:auto 16px 16px;text-align:center;font:14px/1.5 system-ui,sans-serif;color:#f3f3f3;background:#171717;border-radius:8px;padding:8px 12px}
.elm-status:empty{display:none}
@media(prefers-reduced-motion:reduce){.elm-viewport{cursor:default}}
`;

/** A rubbery surface on a damped height field that stretches under the pointer, rendered with three.js. Fills its parent. */
export function ElasticMesh({ className, style, ...props }) {
  const root = useRef(null);
  const engine = useRef(null);
  const config = toConfig(props);
  const latest = useRef(config);
  const key = JSON.stringify(config);

  // Declared before the mount effect so a remount always starts from the newest props.
  useEffect(() => {
    latest.current = config;
    engine.current?.update(config);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  useEffect(() => {
    const handle = createElasticMesh(root.current, latest.current);
    engine.current = handle;
    return () => {
      handle.destroy();
      engine.current = null;
    };
  }, []);

  return (
    <>
      <style href="hx-drops-elastic-mesh" precedence="default">{CSS}</style>
      <div
        ref={root}
        className={className ? `elm-viewport ${className}` : 'elm-viewport'}
        style={style}
        role="group"
        tabIndex={0}
        aria-label="Elastic mesh. Move the pointer or drag to stretch. With keyboard focus, press Enter to grab, arrow keys to move, and Escape to release."
      >
        <span className="elm-status" role="status" />
      </div>
    </>
  );
}

export default ElasticMesh;
