export type ProjectionMark = {
  key: string;
  x0: number;
  x1: number;
  y0: number;
  y1: number;
  height: number;
  tone: 'positive' | 'negative' | 'neutral' | 'model';
  label: string;
  /** Published server Bias, normalized to [-1,1]; absent is not measured zero. */
  bias?: number;
};
export type ProjectionTick = { at: number; label: string; displayLabel?: string };
export type ProjectionCamera = { yaw: number; pitch: number; zoom: number; panX: number; panY: number };
export type ProjectionHeightDomain = 'positive' | 'signed';
export type ProjectionInstrument = 'positioning' | 'risk' | 'depth';
export type ProjectionPreset = 'isometric' | 'elevation' | 'end' | 'profile';
export type ProjectionStats = {
  draws: number; drawCalls: number; pickDraws: number; durationMs: number;
  buffers: number; programs: number; vertexArrays: number; framebuffers: number;
  textures: number; renderbuffers: number; contexts: number; suspended: boolean;
};
export const MAX_PROJECTION_MARKS = 20_000;
export const DEFAULT_PROJECTION_CAMERA: Readonly<ProjectionCamera> = { yaw: -0.35, pitch: 0.68, zoom: 1, panX: 0, panY: 0 };
const POSITIONING_CAMERA: Readonly<ProjectionCamera> = { ...DEFAULT_PROJECTION_CAMERA, yaw: -0.46, pitch: 0.43 };
const STRIDE = 7;
const TONES = { positive: 0, negative: 1, neutral: 2, model: 3 };
const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

/** Reject invalid geometry rather than manufacturing clipped economic mass. */
export function projectionProblem(marks: readonly ProjectionMark[]): string | null {
  if (marks.length > MAX_PROJECTION_MARKS) return `Graphic limit is ${MAX_PROJECTION_MARKS.toLocaleString()} rows; all rows remain available in the exact-row selector.`;
  const keys = new Set<string>();
  for (const mark of marks) {
    if (keys.has(mark.key)) return 'Duplicate row keys cannot be projected unambiguously.';
    keys.add(mark.key);
    if (![mark.x0, mark.x1, mark.y0, mark.y1, mark.height].every(Number.isFinite)
      || mark.x0 < 0 || mark.x1 > 1 || mark.x1 < mark.x0
      || mark.y0 < 0 || mark.y1 > 1 || mark.y1 < mark.y0 || Math.abs(mark.height) > 1
      || (mark.bias !== undefined && (!Number.isFinite(mark.bias) || Math.abs(mark.bias) > 1))
      || !(mark.tone in TONES)) return 'Invalid normalized bounds; graphic withheld, exact rows retained.';
  }
  return null;
}

export function projectionInstances(marks: readonly ProjectionMark[]): { all: Float32Array; flat: Float32Array; points: Float32Array } {
  const problem = projectionProblem(marks);
  if (problem) throw new RangeError(problem);
  let flatCount = 0, pointCount = 0;
  for (const mark of marks) {
    if (mark.height === 0 || mark.x0 === mark.x1 || mark.y0 === mark.y1) flatCount++;
    if (mark.height === 0 && mark.x0 === mark.x1 && mark.y0 === mark.y1) pointCount++;
  }
  const all = new Float32Array(marks.length * STRIDE);
  const flat = new Float32Array(flatCount * STRIDE);
  const points = new Float32Array(pointCount * STRIDE);
  let f = 0, p = 0;
  marks.forEach((mark, index) => {
    const offset = index * STRIDE;
    all[offset] = mark.x0; all[offset + 1] = mark.x1;
    all[offset + 2] = mark.y0; all[offset + 3] = mark.y1;
    // Pack the optional display bias beside its original tone; geometry and
    // native row IDs remain unchanged, with no extra per-instance GPU buffer.
    all[offset + 4] = mark.height; all[offset + 5] = mark.bias === undefined ? TONES[mark.tone] : 9 + TONES[mark.tone] * 4 + mark.bias; all[offset + 6] = index + 1;
    if (mark.height === 0 || mark.x0 === mark.x1 || mark.y0 === mark.y1) {
      flat.set(all.subarray(offset, offset + STRIDE), f); f += STRIDE;
    }
    if (mark.height === 0 && mark.x0 === mark.x1 && mark.y0 === mark.y1) {
      points.set(all.subarray(offset, offset + STRIDE), p); p += STRIDE;
    }
  });
  return { all, flat, points };
}

export function boundedProjectionCamera(camera: ProjectionCamera): ProjectionCamera {
  return {
    yaw: Number.isFinite(camera.yaw) ? ((camera.yaw % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2) : DEFAULT_PROJECTION_CAMERA.yaw,
    pitch: clamp(Number.isFinite(camera.pitch) ? camera.pitch : DEFAULT_PROJECTION_CAMERA.pitch, -1.35, 1.35),
    zoom: clamp(Number.isFinite(camera.zoom) ? camera.zoom : 1, 0.5, 2.5),
    panX: clamp(Number.isFinite(camera.panX) ? camera.panX : 0, -0.8, 0.8),
    panY: clamp(Number.isFinite(camera.panY) ? camera.panY : 0, -0.8, 0.8),
  };
}

/** Fit the complete declared box, not the observed heights. Independent floor
 * axes are calibrated for legibility; no footprint, gap or instant is widened.
 * Visible geometry, local ticks and depth picking share this exact transform.
 */
export function projectionMatrix(
  camera: ProjectionCamera, aspect: number, heightDomain: ProjectionHeightDomain = 'signed',
  instrument: ProjectionInstrument = 'positioning',
): Float32Array {
  const c = boundedProjectionCamera(camera);
  const ratio = Number.isFinite(aspect) && aspect > 0 ? aspect : 1;
  const xScale = instrument === 'positioning' ? clamp(ratio * 2.55, 1.45, 6.2)
    : clamp(ratio * 2.2, 1.45, instrument === 'depth' ? 5.2 : 4.4);
  const zScale = instrument === 'positioning' ? 1.9 : 1.7;
  const centerH = heightDomain === 'positive' ? 0.35 : 0;
  const halfH = heightDomain === 'positive' ? 0.35 : 0.7;
  const sy = Math.sin(c.yaw), cy = Math.cos(c.yaw), sp = Math.sin(c.pitch), cp = Math.cos(c.pitch);
  const extentX = Math.abs(cy) * xScale / 2 + Math.abs(sy) * zScale / 2;
  const extentY = Math.abs(sy * sp) * xScale / 2 + Math.abs(cp) * halfH + Math.abs(cy * sp) * zScale / 2;
  const extentZ = Math.abs(sy * cp) * xScale / 2 + Math.abs(sp) * halfH + Math.abs(cy * cp) * zScale / 2;
  const scale = Math.min((instrument === 'positioning' ? 0.818 : 0.8) * ratio / extentX,
    (instrument === 'positioning' ? 0.798 : 0.78) / extentY) * c.zoom;
  const depth = 1 / (extentZ + 1);
  const result = new Float32Array(16);
  result[0] = scale / ratio * cy * xScale;
  result[1] = -scale * sy * sp * xScale;
  result[2] = -sy * cp * xScale * depth;
  result[5] = scale * cp;
  result[6] = -sp * depth;
  result[8] = -scale / ratio * sy * zScale;
  result[9] = -scale * cy * sp * zScale;
  result[10] = -cy * cp * zScale * depth;
  result[12] = c.panX;
  result[13] = c.panY - result[5]! * centerH;
  result[14] = -result[6]! * centerH;
  result[15] = 1;
  return result;
}

export function projectAnchor(matrix: Float32Array, x: number, y: number, height = 0): { x: number; y: number; depth: number; visible: boolean } {
  const wx = x - 0.5, wy = height * 0.7, wz = y - 0.5;
  const w = matrix[3]! * wx + matrix[7]! * wy + matrix[11]! * wz + matrix[15]!;
  const px = (matrix[0]! * wx + matrix[4]! * wy + matrix[8]! * wz + matrix[12]!) / w;
  const py = (matrix[1]! * wx + matrix[5]! * wy + matrix[9]! * wz + matrix[13]!) / w;
  const depth = (matrix[2]! * wx + matrix[6]! * wy + matrix[10]! * wz + matrix[14]!) / w;
  return { x: (px + 1) / 2, y: (1 - py) / 2, depth, visible: w > 0 && Math.abs(px) <= 1 && Math.abs(py) <= 1 && Math.abs(depth) <= 1 };
}

/** A gesture is tied to submitted pixels, not whichever rows happen to be current. */
export type ProjectionPaint = {
  revision: number;
  marks: readonly ProjectionMark[];
  camera: Readonly<ProjectionCamera>;
  width: number; height: number; cssWidth: number; cssHeight: number;
};
export function projectionPickMatches(
  pressed: ProjectionPaint | null, painted: ProjectionPaint | null, pending: ProjectionPaint,
): boolean {
  return pressed !== null && painted !== null
    && pressed.revision === painted.revision && painted.revision === pending.revision
    && pressed.marks === painted.marks && painted.marks === pending.marks
    && pressed.camera === painted.camera && painted.camera === pending.camera
    && pressed.width === painted.width && painted.width === pending.width
    && pressed.height === painted.height && painted.height === pending.height
    && pressed.cssWidth === painted.cssWidth && painted.cssWidth === pending.cssWidth
    && pressed.cssHeight === painted.cssHeight && painted.cssHeight === pending.cssHeight;
}

const VERTEX = `#version 300 es
precision highp float;
layout(location=0) in vec3 position;
layout(location=1) in vec3 normal;
layout(location=2) in vec4 bounds;
layout(location=3) in float height;
layout(location=4) in float tone;
layout(location=5) in float rowId;
uniform mat4 matrix;
uniform float bias;
uniform float pointSize;
out float light;
out float floorDepth;
flat out float directionBias;
flat out int kind;
flat out int identity;
void main() {
  vec3 world = vec3(mix(bounds.x,bounds.y,position.x)-0.5,position.y*height*0.7,mix(bounds.z,bounds.w,position.z)-0.5);
  gl_Position = matrix * vec4(world,1.0);
  gl_Position.z -= bias * gl_Position.w;
  gl_PointSize = pointSize;
  vec3 n = vec3(normal.x, normal.y * (height < 0.0 ? -1.0 : 1.0), normal.z);
  light = 0.48 + 0.52 * max(0.0,dot(n,normalize(vec3(-0.4,0.85,0.5))));
  floorDepth = position.z;
  directionBias = tone >= 8.0 ? mod(tone-8.0,4.0)-1.0 : 2.0;
  kind = tone >= 8.0 ? int(floor((tone-8.0)/4.0)) : int(tone); identity = int(rowId);
}`;
const FRAGMENT = `#version 300 es
precision highp float;
in float light;
in float floorDepth;
flat in float directionBias;
flat in int kind;
flat in int identity;
uniform vec3 palette[4];
uniform vec3 ink;
uniform int mode;
uniform int selectedId;
uniform int positioning;
uniform float opacity;
out vec4 color;
void main() {
  if (mode == 1) color = vec4(float(identity & 255),float((identity >> 8) & 255),float((identity >> 16) & 255),255.0)/255.0;
  else if (mode == 2) color = vec4(ink,opacity);
  else if (mode == 3) color = vec4(ink * mix(0.72,1.0,floorDepth),positioning == 1 ? 0.86 : 0.72);
  else {
    vec3 base = palette[kind];
    if (positioning == 1) base = directionBias > 1.0 ? palette[2]*0.65
      : mix(palette[2],directionBias < 0.0 ? palette[1] : palette[0],abs(directionBias));
    vec3 fill = base*light;
    color = vec4(identity == selectedId && positioning != 1 ? mix(fill,ink,0.15) : fill,1.0);
  }
}`;

function meshes() {
  const faces = [
    [[0,0,0],[0,0,1],[0,1,1],[0,1,0],[-1,0,0]],
    [[1,0,1],[1,0,0],[1,1,0],[1,1,1],[1,0,0]],
    [[0,0,1],[0,0,0],[1,0,0],[1,0,1],[0,-1,0]],
    [[0,1,0],[0,1,1],[1,1,1],[1,1,0],[0,1,0]],
    [[1,0,0],[0,0,0],[0,1,0],[1,1,0],[0,0,-1]],
    [[0,0,1],[1,0,1],[1,1,1],[0,1,1],[0,0,1]],
  ];
  const cube: number[] = [], edges: number[] = [], grid: number[] = [], floor: number[] = [];
  for (const face of faces) for (const i of [0,1,2,0,2,3]) cube.push(...face[i]!, ...face[4]!);
  const vertex = (target: number[], x: number, y: number, z: number) => target.push(x,y,z,0,1,0);
  for (let axis = 0; axis < 3; axis++) for (const a of [0,1]) for (const b of [0,1]) {
    const start = axis === 0 ? [0,a,b] : axis === 1 ? [a,0,b] : [a,b,0];
    const end = [...start]; end[axis] = 1;
    vertex(edges,start[0]!,start[1]!,start[2]!); vertex(edges,end[0]!,end[1]!,end[2]!);
  }
  for (let i = 0; i <= 5; i++) {
    vertex(grid,i/5,0,0); vertex(grid,i/5,0,1);
    vertex(grid,0,0,i/5); vertex(grid,1,0,i/5);
  }
  vertex(grid,0,0,1); vertex(grid,0,1,1);
  // The final segment is omitted only for an explicitly positive domain.
  vertex(grid,0,-1,1); vertex(grid,0,0,1);
  for (const [x,z] of [[0,0],[0,1],[1,1],[0,0],[1,1],[1,0]]) vertex(floor,x!,0,z!);
  return { cube: new Float32Array(cube), edges: new Float32Array(edges), grid: new Float32Array(grid), floor: new Float32Array(floor), point: new Float32Array([0,0,0,0,1,0]) };
}
const MESHES = meshes();

type Resources = {
  program: WebGLProgram; buffers: WebGLBuffer[]; vaos: WebGLVertexArrayObject[];
  cube: WebGLVertexArrayObject; edges: WebGLVertexArrayObject; flat: WebGLVertexArrayObject; points: WebGLVertexArrayObject;
  selection: WebGLVertexArrayObject; grid: WebGLVertexArrayObject; floor: WebGLVertexArrayObject;
  instances: WebGLBuffer; flats: WebGLBuffer; pointInstances: WebGLBuffer; selected: WebGLBuffer;
  framebuffer: WebGLFramebuffer; texture: WebGLTexture; depth: WebGLRenderbuffer;
  matrix: WebGLUniformLocation | null; mode: WebGLUniformLocation | null; bias: WebGLUniformLocation | null;
  palette: WebGLUniformLocation | null; ink: WebGLUniformLocation | null; pointSize: WebGLUniformLocation | null;
  selectedId: WebGLUniformLocation | null; opacity: WebGLUniformLocation | null; positioning: WebGLUniformLocation | null;
};
export type ProjectionRenderer = {
  update: (marks: readonly ProjectionMark[], selected: string | null, domain?: ProjectionHeightDomain) => void;
  reset: () => void;
  preset: (view: ProjectionPreset) => void;
  move: (action: 'left' | 'right' | 'up' | 'down' | 'in' | 'out', mode: 'orbit' | 'pan') => void;
  interaction: (mode: 'orbit' | 'pan') => void;
  dispose: () => void;
};
type RendererOptions = {
  marks: readonly ProjectionMark[]; selected: string | null;
  instrument?: ProjectionInstrument; heightDomain?: ProjectionHeightDomain;
  onSelect: (key: string) => void;
  onAvailable: (available: boolean, reason: string) => void;
  onFrame: (matrix: Float32Array, stats: ProjectionStats) => void;
  colors: () => { palette: Float32Array; ink: Float32Array; grid: Float32Array; floor: Float32Array };
};

/** Event-driven renderer: no animation loop, inertia, network, or global telemetry. */
export function createProjectionRenderer(canvas: HTMLCanvasElement, options: RendererOptions): ProjectionRenderer {
  let marks = options.marks, selected = options.selected;
  let data = projectionInstances(marks);
  let requestedDomain = options.heightDomain ?? 'signed';
  let heightDomain: ProjectionHeightDomain = requestedDomain === 'positive' && !marks.some(mark => mark.height < 0) ? 'positive' : 'signed';
  let camera: ProjectionCamera = { ...(options.instrument === 'positioning' ? POSITIONING_CAMERA : DEFAULT_PROJECTION_CAMERA) };
  let matrix = projectionMatrix(camera, 1, heightDomain, options.instrument);
  let resources: Resources | null = null;
  let disposed = false, lost = false, intersecting = true, frame = 0;
  let width = 0, height = 0, geometryDirty = true, selectionDirty = true;
  let pickWidth = 0, pickHeight = 0;
  let revision = 0, painted: ProjectionPaint | null = null;
  let interactionMode: 'orbit' | 'pan' = 'orbit';
  let selectedIndex = marks.findIndex(mark => mark.key === selected);
  let colors = options.colors();
  const stats: ProjectionStats = { draws: 0, drawCalls: 0, pickDraws: 0, durationMs: 0, buffers: 0, programs: 0, vertexArrays: 0, framebuffers: 0, textures: 0, renderbuffers: 0, contexts: 0, suspended: true };
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, depth: true, preserveDrawingBuffer: false });
  // Context limits are immutable; querying them during each submission stalls the driver.
  const targetLimit = gl ? Math.min(4096, gl.getParameter(gl.MAX_TEXTURE_SIZE) as number, gl.getParameter(gl.MAX_RENDERBUFFER_SIZE) as number) : 4096;
  const pixelSize = () => {
    const cssWidth = canvas.clientWidth, cssHeight = canvas.clientHeight;
    const ratio = Math.min(window.devicePixelRatio || 1, 2, targetLimit / Math.max(cssWidth, cssHeight, 1));
    return { width: Math.max(1, Math.round(cssWidth * ratio)), height: Math.max(1, Math.round(cssHeight * ratio)), cssWidth, cssHeight };
  };
  const pendingPaint = (): ProjectionPaint => ({ revision, marks, camera, ...pixelSize() });
  const controller = new AbortController();
  const listenerOptions = { signal: controller.signal };
  const publish = () => options.onFrame(matrix, { ...stats });
  const clearCounts = () => { stats.buffers = stats.programs = stats.vertexArrays = stats.framebuffers = stats.textures = stats.renderbuffers = 0; };
  const free = () => {
    if (!gl || !resources) return;
    for (const buffer of resources.buffers) gl.deleteBuffer(buffer);
    for (const vao of resources.vaos) gl.deleteVertexArray(vao);
    gl.deleteProgram(resources.program); gl.deleteFramebuffer(resources.framebuffer);
    gl.deleteTexture(resources.texture); gl.deleteRenderbuffer(resources.depth);
    resources = null; clearCounts();
  };
  const build = () => {
    if (!gl) return;
    const buffers: WebGLBuffer[] = [], vaos: WebGLVertexArrayObject[] = [], shaders: WebGLShader[] = [];
    let program: WebGLProgram | null = null, framebuffer: WebGLFramebuffer | null = null;
    let texture: WebGLTexture | null = null, depth: WebGLRenderbuffer | null = null;
    try {
      program = gl.createProgram();
      if (!program) throw new Error('Program allocation failed');
      for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
        const shader = gl.createShader(type);
        if (!shader) throw new Error('Shader allocation failed');
        shaders.push(shader); gl.shaderSource(shader, source); gl.compileShader(shader);
        if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error('Shader compilation unavailable');
        gl.attachShader(program, shader);
      }
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error('Shader link unavailable');
      const buffer = (values?: Float32Array) => {
        const result = gl.createBuffer(); if (!result) throw new Error('Buffer allocation failed');
        buffers.push(result); gl.bindBuffer(gl.ARRAY_BUFFER, result);
        if (values) gl.bufferData(gl.ARRAY_BUFFER, values, gl.STATIC_DRAW);
        return result;
      };
      const cubeMesh = buffer(MESHES.cube), edgeMesh = buffer(MESHES.edges), gridMesh = buffer(MESHES.grid), floorMesh = buffer(MESHES.floor), pointMesh = buffer(MESHES.point);
      const instances = buffer(), flats = buffer(), pointInstances = buffer(), selectionBuffer = buffer();
      const gridInstance = buffer(new Float32Array([0,1,0,1,1,2,0]));
      const vao = (mesh: WebGLBuffer, instancesBuffer: WebGLBuffer) => {
        const result = gl.createVertexArray(); if (!result) throw new Error('Vertex array allocation failed');
        vaos.push(result); gl.bindVertexArray(result); gl.bindBuffer(gl.ARRAY_BUFFER, mesh);
        for (let i = 0; i < 2; i++) { gl.enableVertexAttribArray(i); gl.vertexAttribPointer(i, 3, gl.FLOAT, false, 24, i * 12); }
        gl.bindBuffer(gl.ARRAY_BUFFER, instancesBuffer);
        for (const [index, size, offset] of [[2,4,0],[3,1,16],[4,1,20],[5,1,24]]) {
          gl.enableVertexAttribArray(index!); gl.vertexAttribPointer(index!,size!,gl.FLOAT,false,STRIDE * 4,offset!); gl.vertexAttribDivisor(index!,1);
        }
        return result;
      };
      const cube = vao(cubeMesh,instances), edges = vao(edgeMesh,instances), flat = vao(edgeMesh,flats), points = vao(pointMesh,pointInstances);
      const selection = vao(edgeMesh,selectionBuffer), grid = vao(gridMesh,gridInstance), floor = vao(floorMesh,gridInstance);
      framebuffer = gl.createFramebuffer(); texture = gl.createTexture(); depth = gl.createRenderbuffer();
      if (!framebuffer || !texture || !depth) throw new Error('Picking allocation failed');
      resources = {
        program, buffers, vaos, cube, edges, flat, points, selection, grid, floor,
        instances, flats, pointInstances, selected: selectionBuffer, framebuffer, texture, depth,
        matrix: gl.getUniformLocation(program,'matrix'), mode: gl.getUniformLocation(program,'mode'),
        bias: gl.getUniformLocation(program,'bias'), palette: gl.getUniformLocation(program,'palette[0]'),
        ink: gl.getUniformLocation(program,'ink'), pointSize: gl.getUniformLocation(program,'pointSize'),
        selectedId: gl.getUniformLocation(program,'selectedId'),
        opacity: gl.getUniformLocation(program,'opacity'), positioning: gl.getUniformLocation(program,'positioning'),
      };
      stats.buffers = buffers.length; stats.vertexArrays = vaos.length; stats.programs = 1;
      stats.framebuffers = stats.textures = stats.renderbuffers = stats.contexts = 1;
      width = height = pickWidth = pickHeight = 0; geometryDirty = selectionDirty = true;
      revision++; painted = null;
      options.onAvailable(true, '');
    } catch {
      for (const item of buffers) gl.deleteBuffer(item);
      for (const item of vaos) gl.deleteVertexArray(item);
      if (program) { gl.deleteProgram(program); program = null; }
      if (framebuffer) gl.deleteFramebuffer(framebuffer);
      if (texture) gl.deleteTexture(texture);
      if (depth) gl.deleteRenderbuffer(depth);
      resources = null; clearCounts();
      options.onAvailable(false, 'WebGL2 initialization unavailable; use the exact plan view.');
    } finally {
      for (const shader of shaders) { if (program) gl.detachShader(program, shader); gl.deleteShader(shader); }
      gl.bindVertexArray(null);
    }
  };
  const suspended = () => disposed || lost || !resources || document.hidden || !intersecting || canvas.clientWidth === 0 || canvas.clientHeight === 0;
  const schedule = () => {
    const pause = suspended();
    if (stats.suspended !== pause) { stats.suspended = pause; publish(); }
    if (pause) { if (frame) cancelAnimationFrame(frame); frame = 0; return; }
    if (!frame) frame = requestAnimationFrame(() => { frame = 0; draw(false); });
  };
  const upload = (buffer: WebGLBuffer, values: Float32Array) => {
    gl!.bindBuffer(gl!.ARRAY_BUFFER, buffer); gl!.bufferData(gl!.ARRAY_BUFFER, values, gl!.DYNAMIC_DRAW);
  };
  const issue = (vao: WebGLVertexArrayObject, primitive: number, vertices: number, count: number) => {
    if (!count) return;
    gl!.bindVertexArray(vao); gl!.drawArraysInstanced(primitive,0,vertices,count); stats.drawCalls++;
  };
  const resize = (picking: boolean, size: ProjectionPaint) => {
    if (!gl || !resources) return;
    const { width: w, height: h } = size;
    if (w !== width || h !== height) {
      width = w; height = h; canvas.width = w; canvas.height = h;
    }
    // Large color/depth storage is needed only after the user actually picks.
    if (!picking || (pickWidth === w && pickHeight === h)) return;
    gl.bindTexture(gl.TEXTURE_2D, resources.texture);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.NEAREST); gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA8,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);
    gl.bindRenderbuffer(gl.RENDERBUFFER,resources.depth); gl.renderbufferStorage(gl.RENDERBUFFER,gl.DEPTH_COMPONENT24,w,h);
    gl.bindFramebuffer(gl.FRAMEBUFFER,resources.framebuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,resources.texture,0);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.RENDERBUFFER,resources.depth);
    const complete = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);
    if (!complete) {
      free(); stats.suspended = true;
      options.onAvailable(false,'Depth picking unavailable; use the exact plan view.'); publish();
    } else { pickWidth = w; pickHeight = h; }
  };
  const draw = (picking: boolean) => {
    if (!gl || suspended()) return false;
    const submitted = pendingPaint();
    // Picking may allocate its private target, but must never upload pending geometry
    // or advance the camera against pixels from an earlier visible submission.
    if (picking && (geometryDirty || selectionDirty || !projectionPickMatches(painted, painted, submitted))) return false;
    const start = performance.now();
    resize(picking,submitted);
    const r = resources; if (!r) return false;
    if (geometryDirty) {
      upload(r.instances,data.all); upload(r.flats,data.flat); upload(r.pointInstances,data.points);
      geometryDirty = false;
    }
    if (selectionDirty) {
      selectedIndex = marks.findIndex(mark => mark.key === selected);
      if (selectedIndex >= 0) upload(r.selected,data.all.subarray(selectedIndex * STRIDE,(selectedIndex + 1) * STRIDE));
      selectionDirty = false;
    }
    if (!picking) matrix = projectionMatrix(camera,width / height,heightDomain,options.instrument);
    gl.bindFramebuffer(gl.FRAMEBUFFER,picking ? r.framebuffer : null);
    gl.viewport(0,0,width,height); gl.disable(gl.BLEND); gl.disable(gl.DITHER); gl.disable(gl.CULL_FACE);
    gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.depthMask(true);
    gl.clearColor(0,0,0,0); gl.clearDepth(1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.useProgram(r.program); gl.uniformMatrix4fv(r.matrix,false,matrix); gl.uniform3fv(r.palette,colors.palette);
    gl.uniform1i(r.selectedId,selectedIndex + 1); gl.uniform3fv(r.ink,colors.ink);
    gl.uniform1i(r.positioning,options.instrument === 'positioning' ? 1 : 0); gl.uniform1f(r.opacity,1);
    gl.uniform1f(r.bias,0); gl.uniform1f(r.pointSize,5 * width / submitted.cssWidth);
    if (!picking) {
      gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);
      // The reference floor never writes depth: signed inventory remains visible.
      gl.depthMask(false); gl.uniform1i(r.mode,3); gl.uniform3fv(r.ink,colors.floor);
      issue(r.floor,gl.TRIANGLES,6,1);
      gl.uniform1i(r.mode,2); gl.uniform3fv(r.ink,colors.grid); gl.uniform1f(r.opacity,options.instrument === 'positioning' ? 0.55 : 0.32);
      issue(r.grid,gl.LINES,MESHES.grid.length / 6 - (heightDomain === 'positive' ? 2 : 0),1);
      gl.depthMask(true); gl.disable(gl.BLEND); gl.uniform1f(r.opacity,1);
    }
    gl.uniform1i(r.mode,picking ? 1 : 0);
    gl.uniform3fv(r.ink,colors.ink);
    if (!picking) { gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1,1); }
    issue(r.cube,gl.TRIANGLES,36,marks.length);
    gl.disable(gl.POLYGON_OFFSET_FILL);
    if (picking) issue(r.flat,gl.LINES,24,data.flat.length / STRIDE);
    else {
      // Quiet depth-tested ridges separate adjoining rows without white cages.
      gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);
      gl.uniform1i(r.mode,2); gl.uniform1f(r.bias,0.00001); gl.uniform1f(r.opacity,0.2);
      issue(r.edges,gl.LINES,24,marks.length);
      // Zeroes and instants remain visible, not subject to the subdued ridge ink.
      gl.uniform1f(r.opacity,0.7); issue(r.flat,gl.LINES,24,data.flat.length / STRIDE);
      gl.uniform1f(r.opacity,1); gl.disable(gl.BLEND); gl.uniform1f(r.bias,0);
    }
    issue(r.points,gl.POINTS,1,data.points.length / STRIDE);
    if (!picking && selectedIndex >= 0) {
      gl.uniform1i(r.mode,2); gl.uniform3fv(r.ink,colors.ink); gl.uniform1f(r.bias,0.00004); gl.uniform1f(r.opacity,0.94);
      issue(r.selection,gl.LINES,24,1);
      // A point outline is a symbolic glyph; its floor/height bounds stay exactly zero.
      const mark = marks[selectedIndex]!;
      if (mark.height === 0 && mark.x0 === mark.x1 && mark.y0 === mark.y1) {
        gl.uniform1f(r.pointSize,8 * width / submitted.cssWidth); issue(r.selection,gl.POINTS,1,1);
      }
    }
    gl.bindVertexArray(null);
    if (gl.isContextLost()) { painted = null; return false; }
    if (picking) stats.pickDraws++; else stats.draws++;
    if (!picking) stats.durationMs = Math.min(60_000,Math.max(0,performance.now() - start));
    stats.suspended = false;
    if (!picking) {
      painted = submitted;
      canvas.dispatchEvent(new CustomEvent('projection-frame', { bubbles: true, detail: { durationMs: stats.durationMs, marks: marks.length } }));
    }
    publish();
    return true;
  };
  let pointer: { id: number; x: number; y: number; startX: number; startY: number; dragged: boolean; paint: ProjectionPaint | null; left: number; top: number; rectWidth: number; rectHeight: number } | null = null;
  canvas.addEventListener('pointerdown', event => {
    if (event.button !== 0 || suspended() || pointer) return;
    canvas.focus(); canvas.setPointerCapture(event.pointerId);
    const rect = canvas.getBoundingClientRect();
    const paint = !geometryDirty && !selectionDirty && projectionPickMatches(painted,painted,pendingPaint()) ? painted : null;
    pointer = { id: event.pointerId,x: event.clientX,y: event.clientY,startX: event.clientX,startY: event.clientY,dragged: false,
      paint,left: rect.left,top: rect.top,rectWidth: rect.width,rectHeight: rect.height };
  },listenerOptions);
  canvas.addEventListener('pointermove', event => {
    if (!pointer || pointer.id !== event.pointerId) return;
    const dx = event.clientX - pointer.x, dy = event.clientY - pointer.y;
    pointer.dragged ||= Math.hypot(event.clientX - pointer.startX,event.clientY - pointer.startY) > 3;
    pointer.x = event.clientX; pointer.y = event.clientY;
    if (!pointer.dragged) return;
    camera = boundedProjectionCamera(event.shiftKey || interactionMode === 'pan'
      ? { ...camera,panX: camera.panX + dx / Math.max(1,canvas.clientWidth) * 2,panY: camera.panY - dy / Math.max(1,canvas.clientHeight) * 2 }
      : { ...camera,yaw: camera.yaw - dx * 0.008,pitch: camera.pitch + dy * 0.008 });
    schedule();
  },listenerOptions);
  canvas.addEventListener('pointerup', event => {
    if (!pointer || pointer.id !== event.pointerId) return;
    const gesture = pointer;
    const click = !gesture.dragged && Math.hypot(event.clientX-gesture.startX,event.clientY-gesture.startY) <= 3;
    pointer = null;
    if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
    const rect = canvas.getBoundingClientRect();
    if (!click || !gl || rect.left !== gesture.left || rect.top !== gesture.top || rect.width !== gesture.rectWidth || rect.height !== gesture.rectHeight
      || !projectionPickMatches(gesture.paint,painted,pendingPaint()) || !draw(true)) return;
    if (event.clientX >= rect.left && event.clientX < rect.right && event.clientY >= rect.top && event.clientY < rect.bottom) {
      const pixel = new Uint8Array(4);
      gl.readPixels(Math.floor((event.clientX-rect.left)/rect.width*width),height-1-Math.floor((event.clientY-rect.top)/rect.height*height),1,1,gl.RGBA,gl.UNSIGNED_BYTE,pixel);
      const id = pixel[0]! + (pixel[1]! << 8) + (pixel[2]! << 16);
      if (id > 0 && id <= gesture.paint!.marks.length) options.onSelect(gesture.paint!.marks[id-1]!.key);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);
  },listenerOptions);
  const releasePointer = () => {
    if (pointer && canvas.hasPointerCapture(pointer.id)) canvas.releasePointerCapture(pointer.id);
    pointer = null;
  };
  canvas.addEventListener('pointercancel',releasePointer,listenerOptions);
  canvas.addEventListener('lostpointercapture',releasePointer,listenerOptions);
  canvas.addEventListener('wheel', event => {
    if (suspended()) return;
    event.preventDefault();
    const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvas.clientHeight : 1);
    camera = boundedProjectionCamera({ ...camera,zoom: camera.zoom * Math.exp(-clamp(delta,-200,200)*0.002) }); schedule();
  },{ ...listenerOptions,passive: false });
  const preset: ProjectionRenderer['preset'] = view => {
    if (disposed) return;
    const angles = view === 'elevation' ? { yaw: 0,pitch: 0 }
      : view === 'end' ? { yaw: -Math.PI / 2,pitch: 0 }
      : view === 'profile' ? { yaw: 0,pitch: 1.2 } : options.instrument === 'positioning' ? POSITIONING_CAMERA : DEFAULT_PROJECTION_CAMERA;
    camera = { ...(options.instrument === 'positioning' ? POSITIONING_CAMERA : DEFAULT_PROJECTION_CAMERA),...angles }; schedule();
  };
  const reset = () => preset('isometric');
  const move: ProjectionRenderer['move'] = (action, mode) => {
    if (suspended()) return;
    if (action === 'in' || action === 'out') camera = boundedProjectionCamera({ ...camera, zoom: camera.zoom * (action === 'in' ? 1.1 : 1/1.1) });
    else {
      const x = action === 'left' ? -0.1 : action === 'right' ? 0.1 : 0;
      const y = action === 'up' ? 0.1 : action === 'down' ? -0.1 : 0;
      camera = boundedProjectionCamera(mode === 'pan' ? { ...camera,panX: camera.panX+x,panY: camera.panY+y } : { ...camera,yaw: camera.yaw+x,pitch: camera.pitch+y });
    }
    schedule();
  };
  canvas.addEventListener('keydown', event => {
    const step = 0.1;
    if (event.key === 'Home' || event.key.toLowerCase() === 'r') reset();
    else if (event.key === '+' || event.key === '=') camera = boundedProjectionCamera({ ...camera,zoom: camera.zoom * 1.1 });
    else if (event.key === '-') camera = boundedProjectionCamera({ ...camera,zoom: camera.zoom / 1.1 });
    else if (['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)) {
      const x = event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0;
      const y = event.key === 'ArrowUp' ? step : event.key === 'ArrowDown' ? -step : 0;
      camera = boundedProjectionCamera(event.shiftKey ? { ...camera,panX: camera.panX+x,panY: camera.panY+y } : { ...camera,yaw: camera.yaw+x,pitch: camera.pitch+y });
    } else return;
    event.preventDefault(); schedule();
  },listenerOptions);
  canvas.addEventListener('webglcontextlost', event => {
    event.preventDefault(); lost = true; painted = null; releasePointer(); resources = null; clearCounts(); stats.contexts = 0;
    options.onAvailable(false,'Graphics context lost; exact plan view is available while restoration is pending.'); schedule(); publish();
  },listenerOptions);
  canvas.addEventListener('webglcontextrestored', () => { if (!disposed) { lost = false; build(); schedule(); } },listenerOptions);
  document.addEventListener('visibilitychange',() => { if (document.hidden) releasePointer(); schedule(); },listenerOptions);
  const resizeObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(schedule);
  resizeObserver?.observe(canvas);
  window.addEventListener('resize',schedule,listenerOptions);
  const intersectionObserver = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver(entries => {
    intersecting = entries.some(entry => entry.isIntersecting); if (!intersecting) releasePointer(); schedule();
  });
  intersectionObserver?.observe(canvas);
  // Resolve CSS only on actual theme changes, never during a camera submission.
  const recolor = () => { if (!disposed) { colors = options.colors(); revision++; schedule(); } };
  const mutationObserver = new MutationObserver(recolor);
  for (let ancestor: Element | null = canvas.parentElement; ancestor; ancestor = ancestor.parentElement) {
    mutationObserver.observe(ancestor,{ attributes: true,attributeFilter: ['class','style','data-theme','data-risk-palette'] });
  }
  const colorScheme = window.matchMedia('(prefers-color-scheme: dark)');
  const forcedColors = window.matchMedia('(forced-colors: active)');
  colorScheme.addEventListener('change',recolor,listenerOptions);
  forcedColors.addEventListener('change',recolor,listenerOptions);
  if (gl) { stats.contexts = 1; build(); schedule(); }
  else { options.onAvailable(false,'WebGL2 unavailable; the exact plan view remains fully usable.'); publish(); }
  return {
    update(next, key, domain = requestedDomain) {
      if (disposed) return;
      const calibrationDirty = domain !== requestedDomain;
      if (calibrationDirty || next !== marks) {
        requestedDomain = domain;
        heightDomain = domain === 'positive' && !next.some(mark => mark.height < 0) ? 'positive' : 'signed';
        revision++;
      }
      if (next !== marks) {
        data = projectionInstances(next); marks = next;
        geometryDirty = selectionDirty = true;
      }
      if (selected !== key) { selected = key; revision++; selectionDirty = true; }
      if (geometryDirty || selectionDirty || calibrationDirty) schedule();
    },
    reset,
    preset,
    move,
    interaction(mode) { if (!disposed) interactionMode = mode; },
    dispose() {
      if (disposed) return;
      disposed = true; releasePointer(); controller.abort();
      if (frame) cancelAnimationFrame(frame); frame = 0;
      resizeObserver?.disconnect(); intersectionObserver?.disconnect(); mutationObserver.disconnect();
      free(); gl?.getExtension('WEBGL_lose_context')?.loseContext(); stats.contexts = 0; stats.suspended = true; publish();
    },
  };
}
