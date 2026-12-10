import { useEffect, useRef } from 'react'

const PARTICLE_TOTAL = 1800
const PARTICLE_STRIDE = 10
const PARTICLE_PALETTE = [
  [0.39, 0.24, 0.82],
  [0.58, 0.43, 0.96],
  [0.2, 0.57, 0.48],
  [0.46, 0.76, 0.65],
  [0.78, 0.67, 0.96],
]

const VERTEX_SHADER = `#version 300 es
in vec3 aOffset;
in float aSize;
in float aPhase;
in float aAlpha;
in vec3 aColor;
in float aGroup;
uniform vec2 uResolution;
uniform vec2 uMouse;
uniform float uTime;
uniform float uScroll;
uniform float uSide;
out vec3 vColor;
out float vAlpha;
out float vGroup;
void main() {
  float aspect = uResolution.x / max(uResolution.y, 1.0);
  vec3 point = aOffset;
  point.xy += aGroup * vec2(sin(uTime * 0.00022 + aPhase) * 0.018, cos(uTime * 0.00019 + aPhase) * 0.016);
  float yaw = uScroll * 0.2 + uMouse.x * 0.04 + sin(uTime * 0.000025) * 0.015;
  float cy = cos(yaw);
  float sy = sin(yaw);
  point = vec3(point.x * cy - point.z * sy, point.y, point.x * sy + point.z * cy);
  float roll = uScroll * 0.1 + sin(uTime * 0.000018) * 0.012;
  float cr = cos(roll);
  float sr = sin(roll);
  point.xy = vec2(point.x * cr - point.y * sr, point.x * sr + point.y * cr);
  float pitch = 0.04 + uMouse.y * 0.06 + sin(uScroll * 3.1415926) * 0.025;
  float cp = cos(pitch);
  float sp = sin(pitch);
  point = vec3(point.x, point.y * cp - point.z * sp, point.y * sp + point.z * cp);
  float perspective = 1.7 / (2.2 - point.z * 0.3);
  gl_Position = vec4(point.x * perspective * 1.32 / aspect, point.y * perspective * 1.32, point.z * 0.06, 1.0);
  gl_PointSize = clamp(aSize * uResolution.y * 0.8, 1.2, 12.0);
  vColor = aColor;
  vAlpha = aAlpha * (0.78 + 0.22 * sin(uTime * 0.00024 + aPhase));
  vGroup = aGroup;
}`

const FRAGMENT_SHADER = `#version 300 es
precision highp float;
in vec3 vColor;
in float vAlpha;
in float vGroup;
out vec4 outColor;
void main() {
  vec2 sphereXY = (gl_PointCoord - 0.5) * 2.0;
  float radius = length(sphereXY);
  if (radius > 1.0) discard;
  float sphereZ = sqrt(max(1.0 - dot(sphereXY, sphereXY), 0.0));
  vec3 normal = normalize(vec3(sphereXY, sphereZ));
  vec3 light = normalize(vec3(-0.42, 0.5, 0.76));
  float diffuse = max(dot(normal, light), 0.0);
  float specular = pow(diffuse, 14.0) * 0.38;
  float accent = step(1.5, vGroup);
  float edge = 1.0 - smoothstep(0.82, 1.0, radius);
  vec3 color = vColor * (0.3 + diffuse * 0.8) + vec3(specular);
  outColor = vec4(color, vAlpha * edge * (0.85 + accent * 0.15));
}`

const MARK_VERTEX_SHADER = `#version 300 es
const vec2 VERTICES[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
void main() { gl_Position = vec4(VERTICES[gl_VertexID], 0.0, 1.0); }`

const MARK_FRAGMENT_SHADER = `#version 300 es
precision highp float;
uniform vec2 uResolution;
uniform vec2 uMouse;
uniform float uTime;
uniform float uScroll;
uniform float uSide;
out vec4 outColor;
float rayDistance(vec2 point, vec2 endpoint) {
  float along = clamp(dot(point, endpoint), 0.0, 1.0);
  return length(point - endpoint * along) - 0.022;
}
void main() {
  float aspect = uResolution.x / max(uResolution.y, 1.0);
  float radius = max(min(0.3, aspect * 0.3), 0.001) * (1.0 + sin(uTime * 0.00042) * 0.012);
  vec2 position = (gl_FragCoord.xy - uResolution * 0.5) / max(uResolution.y, 1.0);
  float horizontalRoom = max(aspect * 0.5 - radius - 0.025, 0.0);
  float travel = cos(uScroll * 6.2831853);
  float centerX = clamp(travel * horizontalRoom * 0.68 + uSide * 0.025 + uMouse.x * 0.02, -horizontalRoom, horizontalRoom);
  position.x -= centerX;
  position.y -= (0.5 - uScroll) * 0.16 - 0.04;
  float angle = uScroll * 0.24 + uMouse.x * 0.07 + sin(uTime * 0.00018) * 0.025;
  float cosine = cos(angle);
  float sine = sin(angle);
  vec2 point = vec2(position.x * cosine - position.y * sine, position.x * sine + position.y * cosine) / radius;
  if (abs(point.x) > 1.35 || abs(point.y) > 1.35) {
    outColor = vec4(0.0);
    return;
  }
  float rayAngle = floor(atan(point.y, point.x) * 1.2732395 + 0.5) * 0.785398163;
  float distanceToRay = rayDistance(point, vec2(cos(rayAngle), sin(rayAngle)));
  float edge = max(fwidth(distanceToRay), 0.001);
  float stroke = 1.0 - smoothstep(-edge, edge, distanceToRay);
  float glow = exp(-max(distanceToRay, 0.0) * 12.0) * 0.1;
  vec3 violet = vec3(0.52, 0.38, 0.96);
  vec3 teal = vec3(0.18, 0.66, 0.55);
  vec3 color = mix(teal, violet, smoothstep(-0.3, 0.3, position.y));
  float pulse = 0.94 + 0.06 * sin(uTime * 0.0003);
  float sectionPresence = mix(0.62, 0.96, abs(uSide));
  outColor = vec4(color, (stroke * 0.96 + glow) * pulse * sectionPresence);
}`

function randomBetween(min: number, max: number): number {
  return min + Math.random() * (max - min)
}

function writeParticle(
  data: Float32Array,
  index: number,
  point: number[],
  size: number,
  alpha: number,
  group: number,
): void {
  const start = index * PARTICLE_STRIDE
  const color = PARTICLE_PALETTE[Math.floor(Math.random() * PARTICLE_PALETTE.length)]
  data.set([point[0], point[1], point[2], size, Math.random() * Math.PI * 2, alpha, ...color, group], start)
}

function fillAmbient(data: Float32Array, first: number, count: number): void {
  for (let index = 0; index < count; index += 1) {
    const point = [randomBetween(-1.45, 1.45), randomBetween(-1.3, 1.3), randomBetween(-0.6, 0.6)]
    const accent = index % 14 === 0
    const size = accent ? randomBetween(0.012, 0.022) : randomBetween(0.0045, 0.008)
    const alpha = accent ? randomBetween(0.22, 0.35) : randomBetween(0.1, 0.2)
    writeParticle(data, first + index, point, size, alpha, accent ? 2 : 1)
  }
}

function createParticleData(): Float32Array {
  const data = new Float32Array(PARTICLE_TOTAL * PARTICLE_STRIDE)
  fillAmbient(data, 0, PARTICLE_TOTAL)
  return data
}

function compileShader(gl: WebGL2RenderingContext, type: number, source: string): WebGLShader | null {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader
  gl.deleteShader(shader)
  return null
}

function createProgram(
  gl: WebGL2RenderingContext,
  vertexSource: string = VERTEX_SHADER,
  fragmentSource: string = FRAGMENT_SHADER,
): WebGLProgram | null {
  const vertex = compileShader(gl, gl.VERTEX_SHADER, vertexSource)
  const fragment = compileShader(gl, gl.FRAGMENT_SHADER, fragmentSource)
  if (!vertex || !fragment) return null
  const program = gl.createProgram()
  if (!program) return null
  gl.attachShader(program, vertex)
  gl.attachShader(program, fragment)
  gl.linkProgram(program)
  gl.deleteShader(vertex)
  gl.deleteShader(fragment)
  return gl.getProgramParameter(program, gl.LINK_STATUS) ? program : null
}

function bindAttribute(
  gl: WebGL2RenderingContext,
  program: WebGLProgram,
  buffer: WebGLBuffer,
  name: string,
  size: number,
  stride: number,
  offset: number,
  divisor: number,
): void {
  const location = gl.getAttribLocation(program, name)
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
  gl.enableVertexAttribArray(location)
  gl.vertexAttribPointer(location, size, gl.FLOAT, false, stride, offset)
  gl.vertexAttribDivisor(location, divisor)
}

function configureScene(gl: WebGL2RenderingContext, program: WebGLProgram): WebGLBuffer | null {
  const instances = gl.createBuffer()
  if (!instances) return null
  gl.bindBuffer(gl.ARRAY_BUFFER, instances)
  gl.bufferData(gl.ARRAY_BUFFER, createParticleData(), gl.STATIC_DRAW)
  const stride = PARTICLE_STRIDE * Float32Array.BYTES_PER_ELEMENT
  bindAttribute(gl, program, instances, 'aOffset', 3, stride, 0, 1)
  bindAttribute(gl, program, instances, 'aSize', 1, stride, 12, 1)
  bindAttribute(gl, program, instances, 'aPhase', 1, stride, 16, 1)
  bindAttribute(gl, program, instances, 'aAlpha', 1, stride, 20, 1)
  bindAttribute(gl, program, instances, 'aColor', 3, stride, 24, 1)
  bindAttribute(gl, program, instances, 'aGroup', 1, stride, 36, 1)
  return instances
}

type PointerCoordinates = { x: number; y: number }
type PointerEventCoordinates = { clientX: number; clientY: number }
type SceneUniforms = {
  resolution: WebGLUniformLocation | null
  mouse: WebGLUniformLocation | null
  time: WebGLUniformLocation | null
  scroll: WebGLUniformLocation | null
  side: WebGLUniformLocation | null
}

function getUniforms(gl: WebGL2RenderingContext, program: WebGLProgram): SceneUniforms {
  return {
    resolution: gl.getUniformLocation(program, 'uResolution'),
    mouse: gl.getUniformLocation(program, 'uMouse'),
    time: gl.getUniformLocation(program, 'uTime'),
    scroll: gl.getUniformLocation(program, 'uScroll'),
    side: gl.getUniformLocation(program, 'uSide'),
  }
}

function setUniforms(
  gl: WebGL2RenderingContext,
  uniforms: SceneUniforms,
  width: number,
  height: number,
  time: number,
  scroll: number,
  pointer: PointerCoordinates | null,
  side: number,
): void {
  gl.uniform2f(uniforms.resolution, width, height)
  gl.uniform2f(uniforms.mouse, pointer?.x ?? 0, pointer?.y ?? 0)
  gl.uniform1f(uniforms.time, time)
  gl.uniform1f(uniforms.scroll, scroll)
  gl.uniform1f(uniforms.side, side)
}

function sectionVisibility(section: HTMLElement): number {
  const bounds = section.getBoundingClientRect()
  const visibleHeight = Math.max(0, Math.min(bounds.bottom, window.innerHeight) - Math.max(bounds.top, 0))
  return visibleHeight / Math.max(window.innerHeight, 1)
}

function getCenteredParticleSide(): number {
  const center = window.innerHeight * 0.5
  const sections = document.querySelectorAll<HTMLElement>('.dala-experience main [data-particle-side]')
  for (let index = sections.length - 1; index >= 0; index -= 1) {
    const section = sections[index]
    const bounds = section.getBoundingClientRect()
    if (bounds.top <= center && bounds.bottom >= center) return Number(section.dataset.particleSide)
  }
  return 1
}

function getActiveParticleSide(): number {
  const sections = document.querySelectorAll<HTMLElement>('.dala-experience main [data-particle-side]')
  let weightedSide = 0
  let visibleWeight = 0
  sections.forEach((section) => {
    const weight = sectionVisibility(section)
    if (weight <= 0.02) return
    weightedSide += Number(section.dataset.particleSide) * weight
    visibleWeight += weight
  })
  return visibleWeight > 0 ? weightedSide / visibleWeight : getCenteredParticleSide()
}

/** A smooth animated mark and ambient point sprites share the page background. */
export default function DalaParticleField() {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const canvas = canvasRef.current
    const gl = canvas?.getContext('webgl2', { alpha: true, antialias: false, powerPreference: 'high-performance' })
    if (!canvas || !gl) return
    const program = createProgram(gl)
    if (!program) return
    const markProgram = createProgram(gl, MARK_VERTEX_SHADER, MARK_FRAGMENT_SHADER)
    if (!markProgram) {
      gl.deleteProgram(program)
      return
    }
    const instances = configureScene(gl, program)
    if (!instances) {
      gl.deleteProgram(program)
      gl.deleteProgram(markProgram)
      return
    }
    const uniforms = getUniforms(gl, program)
    const markUniforms = getUniforms(gl, markProgram)
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    let frame = 0
    let width = 0
    let height = 0
    let scroll = 0
    let targetScroll = 0
    let side = 1
    let targetSide = 1
    let pointer: PointerCoordinates = { x: 0, y: 0 }
    let targetPointer: PointerCoordinates = { x: 0, y: 0 }
    const resize = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 1.5)
      width = Math.round(canvas.clientWidth * ratio)
      height = Math.round(window.innerHeight * ratio)
      canvas.width = width
      canvas.height = height
      gl.viewport(0, 0, canvas.width, canvas.height)
    }
    const render = (time = 0) => {
      gl.clearColor(0, 0, 0, 0)
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
      gl.useProgram(program)
      const responsiveSide = width / Math.max(height, 1) < 0.38 ? side * 0.65 : side
      const activeScroll = motion.matches ? 0 : scroll
      const activePointer = motion.matches ? null : pointer
      const activeSide = motion.matches ? 0 : responsiveSide
      setUniforms(gl, uniforms, width, height, time, activeScroll, activePointer, activeSide)
      gl.drawArraysInstanced(gl.POINTS, 0, 1, PARTICLE_TOTAL)
      gl.useProgram(markProgram)
      setUniforms(gl, markUniforms, width, height, time, activeScroll, activePointer, activeSide)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    }
    const animate = (time: number) => {
      scroll += (targetScroll - scroll) * 0.07
      side += (targetSide - side) * 0.09
      pointer = {
        x: pointer.x + (targetPointer.x - pointer.x) * 0.075,
        y: pointer.y + (targetPointer.y - pointer.y) * 0.075,
      }
      render(time)
      if (!motion.matches) frame = requestAnimationFrame(animate)
    }
    const syncScroll = () => {
      const distance = document.documentElement.scrollHeight - window.innerHeight
      targetScroll = distance > 0 ? Math.max(0, Math.min(1, window.scrollY / distance)) : 0
      targetSide = getActiveParticleSide()
    }
    const start = () => {
      cancelAnimationFrame(frame)
      render()
      if (!motion.matches) frame = requestAnimationFrame(animate)
    }
    const movePointer = (event: PointerEventCoordinates) => {
      const bounds = canvas.getBoundingClientRect()
      if (event.clientX < bounds.left) {
        resetPointer()
        return
      }
      targetPointer = {
        x: ((event.clientX - bounds.left) / Math.max(bounds.width, 1) - 0.5) * 2,
        y: (event.clientY / Math.max(window.innerHeight, 1) - 0.5) * -2,
      }
    }
    const resetPointer = () => { targetPointer = { x: 0, y: 0 } }
    const resizeScene = () => {
      resize()
      syncScroll()
    }
    resizeScene()
    syncScroll()
    gl.enable(gl.BLEND)
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA)
    gl.disable(gl.DEPTH_TEST)
    start()
    window.addEventListener('resize', resizeScene)
    window.addEventListener('scroll', syncScroll, { passive: true })
    window.addEventListener('pointermove', movePointer, { passive: true })
    window.addEventListener('blur', resetPointer)
    motion.addEventListener('change', start)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', resizeScene)
      window.removeEventListener('scroll', syncScroll)
      window.removeEventListener('pointermove', movePointer)
      window.removeEventListener('blur', resetPointer)
      motion.removeEventListener('change', start)
      gl.deleteProgram(program)
      gl.deleteProgram(markProgram)
      gl.deleteBuffer(instances)
    }
  }, [])

  return <canvas ref={canvasRef} className="dala-particle-canvas" aria-hidden="true" />
}
