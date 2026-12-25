import { lazy, Suspense } from 'react';

/* HorizonX Drops Elastic Mesh (MIT), loaded on demand so three.js stays out of
   the main bundle. Dark terminal palette: near-black tape, mint grid. */
const ElasticMesh = lazy(() => import('./drops/elastic-mesh'));

const MESH = {
  color1: '#0e1512',
  color2: '#040706',
  highlight: '#bfffd9',
  showGrid: true,
  gridDensity: 26,
  gridOpacity: 0.16,
  gridColor: '#3fff8b',
  stiffness: 0.055,
  damping: 0.22,
  grabRadius: 0.55,
  pull: 0.34,
  wobble: 4,
  tilt: 10,
  shading: 0.42,
  resolution: 34,
  borderRadius: 0,
};

export default function MarketSurface() {
  return (
    <figure className="glass-card market-surface">
      <figcaption className="market-surface__copy">
        <p className="market-surface__label">
          <i aria-hidden="true" />
          Fig. 01 · Tape surface
        </p>
        <p className="market-surface__text">
          A damped grid that stretches under the pointer. It is a drawing, not price data.
        </p>
        <p className="market-surface__keys">
          Drag to stretch · keyboard: focus the surface, Enter to grab, arrow keys to move.
        </p>
      </figcaption>
      <div className="market-surface__stage">
        <Suspense fallback={<div className="market-surface__loading" aria-hidden="true" />}>
          <ElasticMesh {...MESH} />
        </Suspense>
      </div>
    </figure>
  );
}
