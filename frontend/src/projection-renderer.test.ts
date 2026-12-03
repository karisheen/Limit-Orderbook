import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  boundedProjectionCamera, DEFAULT_PROJECTION_CAMERA, MAX_PROJECTION_MARKS,
  projectionInstances, projectionMatrix, projectionProblem, projectAnchor, projectionPickMatches, createProjectionRenderer,
  type ProjectionMark, type ProjectionPaint, type ProjectionStats,
} from './projection-renderer.ts';

const cell: ProjectionMark = { key: 'native-row', x0: 0.125, x1: 0.375, y0: 0.25, y1: 0.75, height: 0.5, tone: 'positive', label: 'Exact source row' };

test('signed cuboid instances retain independent discrete bounds and native ordering', () => {
  const marks: ProjectionMark[] = [cell, { ...cell,key: 'short',height: -0.75,tone: 'negative' }, { ...cell,key: 'model',x0: 0.5,x1: 1,height: 1,tone: 'model' }];
  const { all,flat,points } = projectionInstances(marks);
  assert.deepEqual(Array.from(all), [
    0.125,0.375,0.25,0.75,0.5,0,1,
    0.125,0.375,0.25,0.75,-0.75,1,2,
    0.5,1,0.25,0.75,1,3,3,
  ]);
  assert.equal(flat.length,0);
  assert.equal(points.length,0);
  assert.equal(marks[1]!.height,-0.75);
});

test('zero and instant footprints never acquire artificial width, duration, or inventory', () => {
  const marks: ProjectionMark[] = [
    { ...cell,key: 'zero',height: 0 },
    { ...cell,key: 'instant',x1: cell.x0,height: -1 },
    { ...cell,key: 'price-point',y1: cell.y0 },
    { ...cell,key: 'vertical-line',x1: cell.x0,y1: cell.y0 },
    { ...cell,key: 'point',x1: cell.x0,y1: cell.y0,height: 0 },
  ];
  const { all,flat,points } = projectionInstances(marks);
  assert.deepEqual(flat,all);
  assert.deepEqual(Array.from(points),[cell.x0,cell.x0,cell.y0,cell.y0,0,0,5]);
  for (let i = 0; i < marks.length; i++) {
    const offset = i*7;
    const volume = (all[offset+1]!-all[offset]!)*(all[offset+3]!-all[offset+2]!)*all[offset+4]!;
    assert.ok(volume === 0, `${marks[i]!.key} must have zero volume`);
  }
  assert.equal(all[11],-1); // Signed instantaneous sheet is not converted into a positive bar.
});

test('tiny but nonzero inventory is not raised to a minimum financial height', () => {
  const height = 1e-10;
  const { all,flat,points } = projectionInstances([{ ...cell,height }]);
  assert.equal(all[4],Math.fround(height));
  assert.equal(flat.length,0);
  assert.equal(points.length,0);
});

test('non-finite, reversed, and out-of-domain bounds are withheld rather than clipped', () => {
  const invalid: Partial<ProjectionMark>[] = [
    { x0: NaN },{ x1: Infinity },{ y0: -Infinity },{ height: NaN },
    { x0: -0.001 },{ x1: 1.001 },{ y0: -0.001 },{ y1: 1.001 },
    { x0: 0.8,x1: 0.2 },{ y0: 0.8,y1: 0.2 },{ height: -1.001 },{ height: 1.001 },
  ];
  for (const patch of invalid) {
    const mark = { ...cell,...patch };
    assert.match(projectionProblem([mark])!,/Invalid normalized bounds/);
    assert.throws(() => projectionInstances([mark]),RangeError);
  }
  assert.equal(projectionProblem([{ ...cell,x0: 0,x1: 1,y0: 0,y1: 1,height: -1 }]),null);
});

test('duplicate display labels are allowed but duplicate native row identities are not', () => {
  assert.equal(projectionProblem([cell,{ ...cell,key: 'different-native-contract' }]),null);
  assert.match(projectionProblem([cell,{ ...cell,label: 'Different display label' }])!,/Duplicate row keys/);
  const rows = projectionInstances([cell,{ ...cell,key: 'different-native-contract' }]).all;
  assert.equal(rows[6],1);
  assert.equal(rows[13],2);
});

test('row limit has an inclusive boundary and refuses overflow without dropping rows', () => {
  const marks = Array.from({ length: MAX_PROJECTION_MARKS },(_,i) => ({ ...cell,key: `row-${i}` }));
  assert.equal(projectionProblem(marks),null);
  assert.equal(projectionInstances(marks).all.at(-1),MAX_PROJECTION_MARKS);
  marks.push({ ...cell,key: 'overflow' });
  assert.match(projectionProblem(marks)!,/Graphic limit/);
  assert.throws(() => projectionInstances(marks),RangeError);
  assert.equal(marks.length,MAX_PROJECTION_MARKS+1);
});

test('empty populations have no manufactured cells or point markers', () => {
  const data = projectionInstances([]);
  assert.equal(data.all.byteLength+data.flat.byteLength+data.points.byteLength,0);
  assert.equal(projectionProblem([]),null);
});

test('camera bounds keep zoom, pan and orbit finite without changing native geometry', () => {
  const bounded = boundedProjectionCamera({ yaw: 100*Math.PI,pitch: 100,zoom: 100,panX: -100,panY: 100 });
  assert.ok(bounded.yaw >= 0 && bounded.yaw < 2*Math.PI);
  assert.equal(bounded.pitch,1.35);
  assert.equal(bounded.zoom,2.5);
  assert.equal(bounded.panX,-0.8);
  assert.equal(bounded.panY,0.8);
  const invalid = boundedProjectionCamera({ yaw: NaN,pitch: Infinity,zoom: -Infinity,panX: NaN,panY: Infinity });
  assert.ok(Object.values(invalid).every(Number.isFinite));
  assert.equal(boundedProjectionCamera({ ...DEFAULT_PROJECTION_CAMERA,zoom: 0 }).zoom,0.5);
});

test('camera-synchronized anchors preserve sign across the base and parallel depth order', () => {
  const matrix = projectionMatrix({ ...DEFAULT_PROJECTION_CAMERA,yaw: 0,pitch: 0 },1.5);
  const base = projectAnchor(matrix,0.5,0.5,0);
  const positive = projectAnchor(matrix,0.5,0.5,0.5);
  const negative = projectAnchor(matrix,0.5,0.5,-0.5);
  assert.equal(base.x,0.5);
  assert.equal(base.y,0.5);
  assert.ok(positive.y < base.y);
  assert.ok(negative.y > base.y);
  const near = projectAnchor(matrix,0.5,0.9,0);
  const far = projectAnchor(matrix,0.5,0.1,0);
  assert.equal(near.x,far.x);
  assert.equal(near.y,far.y);
  assert.ok(near.depth < far.depth,'overlapping projected anchors retain their actual foremost depth');
  assert.ok([base,positive,negative,near,far].every(anchor => anchor.visible));
});

test('pan moves axes and cuboids together while reset is deterministic', () => {
  const initial = projectionMatrix(DEFAULT_PROJECTION_CAMERA,1.8);
  const anchor = projectAnchor(initial,0.25,0.75,0.5);
  const panned = projectAnchor(projectionMatrix({ ...DEFAULT_PROJECTION_CAMERA,panX: 0.2,panY: -0.2 },1.8),0.25,0.75,0.5);
  assert.ok(Math.abs(panned.x-anchor.x-0.1) < 1e-7);
  assert.ok(Math.abs(panned.y-anchor.y-0.1) < 1e-7);
  const turned = projectAnchor(projectionMatrix({ ...DEFAULT_PROJECTION_CAMERA,yaw: 1.2 },1.8),0.25,0.75,0.5);
  assert.notEqual(turned.x,anchor.x);
  assert.deepEqual(projectionMatrix(DEFAULT_PROJECTION_CAMERA,1.8),initial);
});

test('off-screen anchors are explicitly clipped instead of pinned to a misleading edge', () => {
  const matrix = projectionMatrix({ ...DEFAULT_PROJECTION_CAMERA,zoom: 2.5,panX: 0.8,panY: 0.8 },0.3);
  assert.equal(projectAnchor(matrix,1,0,1).visible,false);
  assert.ok(Array.from(matrix).every(Number.isFinite));
});

test('fixed normalized signed domain fits desktop and portrait without data-dependent height scaling', () => {
  for (const aspect of [0.65,1,1.8,2.7,4]) {
    const matrix = projectionMatrix(DEFAULT_PROJECTION_CAMERA,aspect);
    const corners = [0,1].flatMap(x => [0,1].flatMap(y => [-1,1].map(h => projectAnchor(matrix,x,y,h))));
    assert.ok(corners.every(p => p.visible && p.x >= 0.09 && p.x <= 0.91 && p.y >= 0.1 && p.y <= 0.9));
    const extentX = Math.max(...corners.map(p => p.x))-Math.min(...corners.map(p => p.x));
    const extentY = Math.max(...corners.map(p => p.y))-Math.min(...corners.map(p => p.y));
    assert.ok(extentX >= 0.7 || extentY >= 0.7,'the fitted domain occupies the figure, rather than a tiny central island');
    const base = projectAnchor(matrix,0.5,0.5,0);
    const half = projectAnchor(matrix,0.5,0.5,0.5);
    const full = projectAnchor(matrix,0.5,0.5,1);
    assert.ok(Math.abs((base.y-half.y)*2-(base.y-full.y)) < 1e-7,'height is linear, not perspective magnification');
  }
});

test('replacement between paint and pointerdown is not pickable until a new gesture sees it', () => {
  const rows = [cell];
  const paint: ProjectionPaint = { revision: 1,marks: rows,camera: DEFAULT_PROJECTION_CAMERA,width: 800,height: 500,cssWidth: 800,cssHeight: 500 };
  const replaced = { ...paint,revision: 2,marks: [{ ...cell,key: 'replacement-native-row' }] };
  assert.equal(projectionPickMatches(paint,paint,replaced),false);
  assert.equal(projectionPickMatches(null,replaced,replaced),false);
  assert.equal(projectionPickMatches(paint,replaced,replaced),false);
  assert.equal(projectionPickMatches(replaced,replaced,replaced),true);
  assert.equal(replaced.marks[0]!.key,'replacement-native-row');
});

test('replacement, camera, pixel size and css resize invalidate an in-flight gesture before picking', () => {
  const paint: ProjectionPaint = { revision: 4,marks: [cell],camera: DEFAULT_PROJECTION_CAMERA,width: 800,height: 500,cssWidth: 800,cssHeight: 500 };
  const changes: ProjectionPaint[] = [
    { ...paint,revision: 5 },
    { ...paint,marks: [{ ...cell,key: 'other-native-row' }] },
    { ...paint,camera: { ...DEFAULT_PROJECTION_CAMERA,yaw: 0.4 } },
    { ...paint,camera: { ...DEFAULT_PROJECTION_CAMERA,zoom: 1.1 } },
    { ...paint,camera: { ...DEFAULT_PROJECTION_CAMERA,panX: 0.1 } },
    { ...paint,width: 1600,height: 1000 },
    { ...paint,cssWidth: 400,cssHeight: 250 },
  ];
  assert.equal(projectionPickMatches(null,null,paint),false);
  assert.equal(projectionPickMatches(paint,paint,paint),true);
  for (const pending of changes) {
    assert.equal(projectionPickMatches(paint,paint,pending),false,'pending change is rejected before any pick draw');
    assert.equal(projectionPickMatches(paint,pending,pending),false,'a newer visible draw cannot retarget an older gesture');
  }
});

test('positive and signed calibration fit the declared box at each instrument size without changing dimensions', () => {
  for (const instrument of ['positioning','risk','depth'] as const) {
    for (const domain of ['positive','signed'] as const) {
      for (const aspect of [390/340,1440/650,0.65,4]) {
        const matrix = projectionMatrix(DEFAULT_PROJECTION_CAMERA,aspect,domain,instrument);
        const heights = domain === 'positive' ? [0,1] : [-1,1];
        const corners = [0,1].flatMap(x => [0,1].flatMap(y => heights.map(h => projectAnchor(matrix,x,y,h))));
        assert.ok(corners.every(p => p.visible && p.x >= 0.09 && p.x <= 0.91 && p.y >= 0.1 && p.y <= 0.9));
        const extentX = Math.max(...corners.map(p => p.x))-Math.min(...corners.map(p => p.x));
        const extentY = Math.max(...corners.map(p => p.y))-Math.min(...corners.map(p => p.y));
        assert.ok(extentX >= 0.7 || extentY >= 0.7);
        const a = projectAnchor(matrix,0.2,0.25,0.25);
        const b = projectAnchor(matrix,0.4,0.25,0.25);
        const c = projectAnchor(matrix,0.6,0.25,0.25);
        assert.ok(Math.abs((b.x-a.x)-(c.x-b.x)) < 1e-7,'equal source widths stay equal');
        const d = projectAnchor(matrix,0.2,0.5,0.25);
        const e = projectAnchor(matrix,0.2,0.75,0.25);
        assert.ok(Math.abs((d.y-a.y)-(e.y-d.y)) < 1e-7,'independent cohort/bin spacing stays linear');
      }
    }
  }
});

test('positive baseline is below the center while signed zero retains negative geometry and depth parity', () => {
  for (const domain of ['positive','signed'] as const) {
    const camera = { ...DEFAULT_PROJECTION_CAMERA,yaw: 0,pitch: 0 };
    const matrix = projectionMatrix(camera,1.8,domain,'depth');
    const base = projectAnchor(matrix,0.5,0.5);
    const top = projectAnchor(matrix,0.5,0.5,1);
    assert.ok(top.y < base.y);
    assert.ok(Math.abs((top.y+base.y)/2-(domain === 'positive' ? 0.5 : (top.y+0.5)/2)) < 1e-7);
    if (domain === 'positive') assert.ok(base.y > 0.5);
    else {
      const bottom = projectAnchor(matrix,0.5,0.5,-1);
      assert.equal(base.y,0.5);
      assert.ok(bottom.visible && bottom.y > base.y);
      assert.ok(Math.abs((bottom.y+top.y)/2-base.y) < 1e-7);
    }
    // Independently reconstruct the shader world coordinate for a supplied
    // cuboid corner; screen anchors and the picker must use the same transform.
    const data = projectionInstances([cell]).all;
    const world = [data[1]!-0.5,data[4]!*0.7,data[3]!-0.5,1];
    const clip = [0,1,2].map(row => world.reduce((sum,value,column) => sum+matrix[column*4+row]!*value,0));
    const anchor = projectAnchor(matrix,cell.x1,cell.y1,cell.height);
    assert.ok(Math.abs(anchor.x-(clip[0]!+1)/2) < 1e-7);
    assert.ok(Math.abs(anchor.y-(1-clip[1]!)/2) < 1e-7);
    assert.ok(Math.abs(anchor.depth-clip[2]!) < 1e-7);
    const near = projectAnchor(matrix,0.5,0.9,0);
    const far = projectAnchor(matrix,0.5,0.1,0);
    assert.ok(near.depth < far.depth);
  }
});

test('published Bias retains sign, neutral zero and missingness without changing native geometry', () => {
  const biases = [-1,-0.5,0,0.5,1,undefined];
  for (const [tone,kind] of [['positive',0],['negative',1],['neutral',2],['model',3]] as const) {
    const marks = biases.map((bias,i) => ({ ...cell,key: `row-${i}`,tone,bias }));
    const data = projectionInstances(marks).all;
    for (let i = 0; i < marks.length; i++) {
      const offset = i*7;
      assert.deepEqual(Array.from(data.subarray(offset,offset+5)),[cell.x0,cell.x1,cell.y0,cell.y1,cell.height]);
      assert.equal(data[offset+6],i+1);
      const encoded = data[offset+5]!;
      if (biases[i] === undefined) assert.equal(encoded,kind,'unpublished is a discrete tone, never measured zero');
      else {
        assert.equal(Math.floor((encoded-8)/4),kind);
        assert.equal((encoded-8)%4-1,biases[i]);
      }
    }
  }
  for (const bias of [NaN,Infinity,-Infinity,-1.001,1.001]) assert.throws(() => projectionInstances([{ ...cell,bias }]),RangeError);
});

test('disposed unavailable renderers cannot restore, recolor, publish or accept replacement geometry', () => {
  const previous = new Map<string,PropertyDescriptor | undefined>();
  let recolor: (() => void) | undefined;
  let disconnected = 0, colorReads = 0, availability = 0;
  const frames: ProjectionStats[] = [];
  const documentTarget = Object.assign(new EventTarget(),{ hidden: false });
  const media = new EventTarget();
  const windowTarget = Object.assign(new EventTarget(),{ matchMedia: () => media });
  const globals = {
    document: documentTarget,window: windowTarget,
    ResizeObserver: undefined,IntersectionObserver: undefined,
    MutationObserver: class {
      constructor(callback: () => void) { recolor = callback; }
      observe() { throw new Error('Detached fixture has no ancestor to observe'); }
      disconnect() { disconnected++; }
    },
  };
  for (const [key,value] of Object.entries(globals)) {
    previous.set(key,Object.getOwnPropertyDescriptor(globalThis,key));
    Object.defineProperty(globalThis,key,{ configurable: true,writable: true,value });
  }
  try {
    const canvas = Object.assign(new EventTarget(),{ getContext: () => null,parentElement: null,clientWidth: 390,clientHeight: 340 });
    const renderer = createProjectionRenderer(canvas as unknown as HTMLCanvasElement,{
      marks: [cell],selected: null,onSelect: () => assert.fail('Disposed rows cannot be selected'),
      onAvailable: () => { availability++; },onFrame: (_matrix,stats) => { frames.push(stats); },
      colors: () => { colorReads++; return { palette: new Float32Array(12),ink: new Float32Array(3),grid: new Float32Array(3),floor: new Float32Array(3) }; },
    });
    renderer.dispose();
    const published = frames.length;
    renderer.reset(); renderer.preset('elevation'); renderer.move('in','orbit'); renderer.interaction('pan');
    renderer.update([{ ...cell,height: NaN }],cell.key);
    canvas.dispatchEvent(new Event('webglcontextrestored'));
    canvas.dispatchEvent(new Event('webglcontextlost',{ cancelable: true }));
    documentTarget.dispatchEvent(new Event('visibilitychange'));
    media.dispatchEvent(new Event('change'));
    recolor?.();
    renderer.dispose();
    assert.equal(availability,1);
    assert.equal(colorReads,1);
    assert.equal(disconnected,1);
    assert.equal(frames.length,published);
    assert.equal(frames.at(-1)!.contexts,0);
    assert.equal(frames.at(-1)!.suspended,true);
    assert.equal(frames.at(-1)!.draws,0);
  } finally {
    for (const [key,descriptor] of previous) {
      if (descriptor) Object.defineProperty(globalThis,key,descriptor);
      else Reflect.deleteProperty(globalThis,key);
    }
  }
});
