import {
  LIFE_HOOK_SECONDS,
  LIFE_IMAGE_FILTER,
  LIFE_PUNCH_MAX_SEC,
  LIFE_PUNCH_MIN_SEC,
  LIFE_PUNCH_SCALE_MAX,
  LIFE_PUNCH_SCALE_MIN,
  lifeCamera,
  lifeHookLayout,
  lifeHookProgress,
  lifeLetterboxKind,
  lifeMotion,
  lifePlateStyle,
  lifePreserveStyle,
  lifeShotFocus,
  lifeStatePulse,
  lifeUsesAuthoredFocus,
  lifeVirtualPhase,
  lifeZoomEndFrame,
  lifeZoomRange,
  punchWindowFrames,
  virtualCameraFocus,
  virtualPhaseZoom,
  type LifeMotionKind,
} from './life-framing';

const failures: string[] = [];
const check = (cond: boolean, message: string) => {
  if (!cond) failures.push(message);
};

check(lifeMotion({motion: 'punch'}) === 'punch', 'punch motion is accepted');
check(lifeMotion({motion: 'whip'}) === 'whip', 'whip motion is accepted');
check(lifeMotion({motion: 'impact'}) === 'impact', 'impact motion is accepted');
check(lifeMotion({motion: 'push'}) === 'push', 'push motion is kept');
check(lifeMotion({motion: 'establishing'}) === 'establishing', 'establishing stays a moving wide shot');
check(lifeMotion({motion: 'hold'}) === 'hold', 'hold stays available for still plates');
check(lifeMotion({shot_kind: 'diagram'}) === 'cut', 'diagram still defaults to cut');
check(lifeMotion({shot_kind: 'archive'}) === 'hold', 'archive still defaults to hold');

const fps = 24;
const punchDur = 48;
const punchFrames = punchWindowFrames(punchDur, fps);
const punchSec = punchFrames / fps;
check(punchSec >= LIFE_PUNCH_MIN_SEC && punchSec <= LIFE_PUNCH_MAX_SEC, `punch window ${punchSec}s is 0.25–0.45`);

const punchStart = lifeCamera({
  motion: 'punch', frame: 0, fps, duration: punchDur, lead: 0, width: 1080, height: 1920,
  index: 1, actionFrame: 12, portrait: true,
});
const punchEnd = lifeCamera({
  motion: 'punch', frame: punchFrames, fps, duration: punchDur, lead: 0, width: 1080, height: 1920,
  index: 1, actionFrame: 12, portrait: true,
});
const punchHold = lifeCamera({
  motion: 'punch', frame: punchFrames + 10, fps, duration: punchDur, lead: 0, width: 1080, height: 1920,
  index: 1, actionFrame: 12, portrait: true,
});
check(punchEnd.scale >= LIFE_PUNCH_SCALE_MIN && punchEnd.scale <= LIFE_PUNCH_SCALE_MAX,
  `punch settles at ${punchEnd.scale}, expected 1.15–1.22`);
check(punchStart.scale < punchEnd.scale - 0.05, 'punch starts noticeably wider than the settle scale');
check(Math.abs(punchHold.scale - punchEnd.scale) < 0.002, 'punch holds after the push-in');

const whipStart = lifeCamera({
  motion: 'whip', frame: 0, fps, duration: 36, lead: 0, width: 1080, height: 1920,
  index: 2, actionFrame: 0, portrait: true,
});
const whipLater = lifeCamera({
  motion: 'whip', frame: Math.round(fps * 0.5), fps, duration: 36, lead: 0, width: 1080, height: 1920,
  index: 2, actionFrame: 0, portrait: true,
});
check(Math.abs(whipStart.panX) > 40, `whip enters with a lateral pan, got ${whipStart.panX}`);
check(whipStart.blurPx > 2, `whip starts with light blur, got ${whipStart.blurPx}`);
check(whipLater.blurPx < 0.2, 'whip blur clears after the entrance');
check(whipLater.flash === 0 && whipStart.flash === 0, 'whip never flashes black or white');

const impactHit = lifeCamera({
  motion: 'impact', frame: 20, fps, duration: 48, lead: 0, width: 1080, height: 1920,
  index: 0, actionFrame: 20, portrait: true,
});
const impactNext = lifeCamera({
  motion: 'impact', frame: 22, fps, duration: 48, lead: 0, width: 1080, height: 1920,
  index: 0, actionFrame: 20, portrait: true,
});
const impactIdle = lifeCamera({
  motion: 'impact', frame: 30, fps, duration: 48, lead: 0, width: 1080, height: 1920,
  index: 0, actionFrame: 20, portrait: true,
});
check(impactHit.flash > 0.1, `impact flashes at the cut, got ${impactHit.flash}`);
check(Math.abs(impactHit.panX) + Math.abs(impactHit.panY) > 2, 'impact shakes for a couple of frames');
check(impactNext.flash >= 0 && impactNext.flash < impactHit.flash, 'impact flash lasts only 2–3 frames');
check(impactIdle.flash === 0 && Math.abs(impactIdle.panX) < 0.01, 'impact settles after the pulse');

const establishing = virtualPhaseZoom(lifeVirtualPhase('establishing'));
const medium = virtualPhaseZoom(lifeVirtualPhase('medium'));
const detail = virtualPhaseZoom(lifeVirtualPhase('detail'));
check(medium - establishing > 0.05 && detail - medium > 0.05, 'virtual phases use distinct zooms');
const focus = {x: 0.32, y: 0.4};
const wideFocus = virtualCameraFocus(focus, 'establishing');
const tightFocus = virtualCameraFocus(focus, 'detail');
check(Math.abs(wideFocus.x - 0.5) < Math.abs(tightFocus.x - 0.5), 'establishing sits closer to a wide center');
check(Math.abs(tightFocus.x - focus.x) <= Math.abs(wideFocus.x - focus.x), 'detail stays around the subject focus');

check(!lifeLetterboxKind('illustration') && !lifeLetterboxKind('reconstruction'),
  'illustration/reconstruction stay full bleed');
check(lifeLetterboxKind('archive') && lifeLetterboxKind('diagram') && lifeLetterboxKind('simulation'),
  'only archive/diagram/simulation may letterbox');
check(!LIFE_IMAGE_FILTER.includes('sepia'), 'grade filter must not use sepia');
check(LIFE_IMAGE_FILTER.includes('saturate') && LIFE_IMAGE_FILTER.includes('contrast'),
  'grade uses a light saturate/contrast lift');

const hookOpen = lifeHookProgress(1, fps);
const hookGone = lifeHookProgress(Math.round(fps * LIFE_HOOK_SECONDS) + 1, fps);
check(hookOpen.visible && hookOpen.scale > 1.02, 'hook enters with a punch scale');
check(LIFE_HOOK_SECONDS === 1.5, 'hook lasts 1.5 seconds');
check(!hookGone.visible, 'hook clears after 1.5 seconds');

const hookLongPortrait = lifeHookLayout("One click replaced Tariq Mansour's decades of analog craft", 1080, 1920);
const hookShortPortrait = lifeHookLayout('One click changed it all', 1080, 1920);
const hookZhPortrait = lifeHookLayout('一键替代了他三十年手艺', 1080, 1920);
const hookLandscape = lifeHookLayout("One click replaced Tariq Mansour's decades of analog craft", 1920, 1080);
check(hookLongPortrait.top >= Math.round(0.09 * 1920) && hookLongPortrait.top <= Math.round(0.12 * 1920),
  `portrait hook top ${hookLongPortrait.top} should clear search bar and head`);
check(hookLongPortrait.fontSize < hookShortPortrait.fontSize && hookLongPortrait.fontSize <= 50,
  `long hook font ${hookLongPortrait.fontSize} should scale below short hook ${hookShortPortrait.fontSize} and <= 50`);
check(hookLongPortrait.maxLines >= 3, 'portrait hook allows at least 3 lines');
check(hookZhPortrait.fontSize >= 52 && hookZhPortrait.fontSize <= 72,
  `zh hook font ${hookZhPortrait.fontSize} should be readable (52..72)`);
check(hookLandscape.top <= Math.round(0.12 * 1080),
  `landscape hook top ${hookLandscape.top} should stay <= 12%`);

const landscapePunch = lifeCamera({
  motion: 'punch', frame: punchFrames, fps, duration: punchDur, lead: 0, width: 1920, height: 1080,
  index: 1, actionFrame: 12, portrait: false,
});
check(landscapePunch.scale >= LIFE_PUNCH_SCALE_MIN && landscapePunch.scale <= LIFE_PUNCH_SCALE_MAX,
  'punch also settles on landscape frames');

const phasePairs: Array<[string | number, string]> = [
  ['establishing', 'establishing'], ['wide', 'establishing'], [0, 'establishing'], ['0', 'establishing'],
  ['push', 'push'], ['medium', 'push'], [1, 'push'], ['1', 'push'],
  ['punch', 'punch'], ['detail', 'punch'], ['close', 'punch'], [2, 'punch'], ['2', 'punch'],
];
for (const [raw, expected] of phasePairs) {
  check(lifeVirtualPhase(raw) === expected, `phase ${String(raw)} maps to ${expected}, got ${String(lifeVirtualPhase(raw))}`);
}
check(lifeVirtualPhase('nope') === undefined, 'unknown phase is ignored');
check(virtualPhaseZoom('push') === virtualPhaseZoom('medium'), 'push and medium share a phase zoom');
check(virtualPhaseZoom('punch') === virtualPhaseZoom('detail'), 'punch and detail share a phase zoom');

const virtualAt = (
  frame: number,
  motion: LifeMotionKind,
  fields: {
    duration?: number;
    zoomFrom?: number;
    zoomTo?: number;
    virtualCamera?: boolean;
    phase?: string | number;
    virtualZoom?: number;
    index?: number;
    actionFrame?: number;
    framing?: 'wide' | 'medium' | 'close';
  } = {},
) => lifeCamera({
  motion, frame, fps,
  duration: fields.duration ?? 48,
  lead: 0,
  width: 1080,
  height: 1920,
  index: fields.index ?? 0,
  actionFrame: fields.actionFrame ?? 0,
  portrait: true,
  zoomFrom: fields.zoomFrom,
  zoomTo: fields.zoomTo,
  virtualCamera: fields.virtualCamera,
  phase: fields.phase,
  virtualZoom: fields.virtualZoom,
  framing: fields.framing,
});

const openerSpan = 24 - 1;
const openerEndFrame = lifeZoomEndFrame(openerSpan, fps, 'establishing', 'establishing');
const openerStart = virtualAt(0, 'establishing', {duration: 24, zoomFrom: 1, zoomTo: 1.06, virtualCamera: true, phase: 'establishing'});
const openerEnd = virtualAt(openerEndFrame, 'establishing', {duration: 24, zoomFrom: 1, zoomTo: 1.06, virtualCamera: true, phase: 'establishing'});
const openerEarly = virtualAt(Math.round(openerEndFrame * 0.25), 'establishing', {
  duration: 24, zoomFrom: 1, zoomTo: 1.06, virtualCamera: true, phase: 'establishing',
});
const linearEarly = 1 + 0.06 * (Math.round(openerEndFrame * 0.25) / openerEndFrame);
check(openerEndFrame < fps, 'establishing finishes inside the first second');
check(openerStart.scale < 1.01, `establishing starts near 1.00, got ${openerStart.scale}`);
check(openerEnd.scale > 1.05 && openerEnd.scale < 1.07, `establishing reaches about 1.06, got ${openerEnd.scale}`);
check(openerEnd.scale - openerStart.scale > 0.05, 'first and last establishing frames use different scales');
check(openerEarly.scale < linearEarly - 0.004, `zoom eases in instead of ramping linearly (${openerEarly.scale} vs ${linearEarly})`);

const bareStart = virtualAt(0, 'establishing', {duration: 24, phase: 'establishing'});
const bareEnd = virtualAt(openerEndFrame, 'establishing', {duration: 24, phase: 'establishing'});
check(bareEnd.scale - bareStart.scale > 0.05, 'establishing moves 1.00→1.06 without an explicit zoom pair');
const holdStart = virtualAt(0, 'hold', {duration: 24});
const holdEnd = virtualAt(openerEndFrame, 'hold', {duration: 24});
check(Math.abs(holdEnd.scale - holdStart.scale) < 0.001, 'hold does not pretend to be the establishing move');

const longSpan = 72 - 1;
const longEndFrame = lifeZoomEndFrame(longSpan, fps, 'establishing', 'establishing');
const longDone = virtualAt(longEndFrame, 'establishing', {duration: 72, zoomFrom: 1, zoomTo: 1.06, virtualCamera: true, phase: 'establishing'});
const longHeld = virtualAt(longEndFrame + 12, 'establishing', {duration: 72, zoomFrom: 1, zoomTo: 1.06, virtualCamera: true, phase: 'establishing'});
check(longEndFrame < fps, 'a longer establishing shot still moves inside the first second');
check(longDone.scale > 1.05, `opening second reaches the wide zoom, got ${longDone.scale}`);
check(Math.abs(longHeld.scale - longDone.scale) < 0.001, 'establishing holds after the opening second');

const pushStart = virtualAt(0, 'push', {
  zoomFrom: 1.06, zoomTo: 1.16, virtualCamera: true, phase: 'push', virtualZoom: 1.3, framing: 'close', index: 1,
});
const pushEnd = virtualAt(47, 'push', {
  zoomFrom: 1.06, zoomTo: 1.16, virtualCamera: true, phase: 'push', virtualZoom: 1.3, framing: 'close', index: 1,
});
check(Math.abs(pushStart.scale - 1.06) < 0.015, `push starts at zoom_from, got ${pushStart.scale}`);
check(Math.abs(pushEnd.scale - 1.16) < 0.015, `explicit zoom wins over push and phase scale, got ${pushEnd.scale}`);
check(pushEnd.scale - pushStart.scale > 0.05, 'push first and last frames differ');

const punchZoomStart = virtualAt(0, 'punch', {zoomFrom: 1.14, zoomTo: 1.24, virtualCamera: true, phase: 'punch'});
const punchZoomEnd = virtualAt(47, 'punch', {zoomFrom: 1.14, zoomTo: 1.24, virtualCamera: true, phase: 'punch'});
check(Math.abs(punchZoomStart.scale - 1.14) < 0.015, `virtual punch starts at zoom_from, got ${punchZoomStart.scale}`);
check(Math.abs(punchZoomEnd.scale - 1.24) < 0.015 && punchZoomEnd.scale < 1.3,
  `virtual punch ends at zoom_to without a second scale, got ${punchZoomEnd.scale}`);
check(lifeZoomRange({motion: 'punch'}) === undefined, 'plain punch keeps its own scale curve');
check(lifeZoomRange({motion: 'establishing'})?.from === 1 && lifeZoomRange({motion: 'establishing'})?.to === 1.06,
  'establishing defaults to 1.00→1.06');

const capped = virtualAt(47, 'push', {zoomFrom: 1, zoomTo: 3, virtualCamera: true});
check(capped.scale <= 1.36, `zoom stays capped, got ${capped.scale}`);

const zoomedWhip = virtualAt(0, 'whip', {zoomFrom: 1.04, zoomTo: 1.1, virtualCamera: true, index: 2});
check(Math.abs(zoomedWhip.panX) > 40 && zoomedWhip.blurPx > 2, 'explicit zoom keeps the whip entrance');
check(zoomedWhip.scale < 1.12, `whip does not multiply another zoom, got ${zoomedWhip.scale}`);
const zoomedImpact = virtualAt(20, 'impact', {zoomFrom: 1.02, zoomTo: 1.08, virtualCamera: true, actionFrame: 20});
check(zoomedImpact.flash > 0.1, 'explicit zoom keeps the impact flash');
check(zoomedImpact.scale < 1.12, `impact does not stack a second zoom, got ${zoomedImpact.scale}`);

const locked = lifeShotFocus({x: 0.32, y: 0.4}, 'establishing', true);
check(Math.abs(locked.x - 0.32) < 1e-9 && Math.abs(locked.y - 0.4) < 1e-9, 'virtual camera uses the authored focus');
check(lifeUsesAuthoredFocus({virtual_camera: true}) && lifeUsesAuthoredFocus({zoom_from: 1, zoom_to: 1.06}),
  'virtual_camera and explicit zoom lock the focus');
check(!lifeUsesAuthoredFocus({}), 'ordinary plates keep phase framing');

const preservedCamera = virtualAt(47, 'push', {zoomFrom: 1.06, zoomTo: 1.16, virtualCamera: true, phase: 'push'});
const preservedFocus = {x: 0.32, y: 0.4};
const preserved = lifePreserveStyle(preservedCamera, preservedFocus);
const fullBleed = lifePlateStyle(preservedCamera, preservedFocus);
check(preserved.transform === fullBleed.transform, 'preserve passes the same camera transform');
check(preserved.transform === `translate(${preservedCamera.panX}px, ${preservedCamera.panY}px) scale(${preservedCamera.scale})`,
  'preserve keeps virtual zoom and pan');
check(preserved.transformOrigin === '32% 40%', `preserve composes around focus, got ${preserved.transformOrigin}`);
check(preserved.transform.includes('scale(') && preservedCamera.scale > 1.1, 'preserve is not a static filter');

const openerFrame0 = lifeCamera({
  motion: 'establishing', frame: 0, fps, duration: 48, lead: 0, width: 1080, height: 1920,
  index: 0, phase: 'establishing', actionFrame: 0, portrait: true, zoomFrom: 1, zoomTo: 1.06,
  virtualCamera: true, focusX: 0.4, focusY: 0.45,
});
check(openerFrame0.panX === 0 && openerFrame0.panY === 0, 'establishing at scale 1.00 has zero pan');

const pushMid = lifeCamera({
  motion: 'push', frame: 24, fps, duration: 48, lead: 0, width: 1080, height: 1920,
  index: 1, phase: 'push', actionFrame: 0, portrait: true, zoomFrom: 1.06, zoomTo: 1.16,
  virtualCamera: true, focusX: 0.35, focusY: 0.42,
});
const pushBoundX = (pushMid.scale - 1) * Math.min(0.35, 0.65) * 1080;
const pushBoundY = (pushMid.scale - 1) * Math.min(0.42, 0.58) * 1920;
check(Math.abs(pushMid.panX) > 0.5 || Math.abs(pushMid.panY) > 0.5, 'virtual push adds subtle pan drift');
check(Math.abs(pushMid.panX) <= pushBoundX && Math.abs(pushMid.panY) <= pushBoundY, 'virtual push pan stays inside overscan bounds');

const heldMid = lifeCamera({
  motion: 'establishing', frame: 36, fps, duration: 72, lead: 0, width: 1080, height: 1920,
  index: 2, phase: 'establishing', actionFrame: 0, portrait: true, zoomFrom: 1, zoomTo: 1.06,
  virtualCamera: true, focusX: 0.5, focusY: 0.46,
});
const heldBoundX = (heldMid.scale - 1) * 0.5 * 1080;
const heldBoundY = (heldMid.scale - 1) * 0.46 * 1920;
check(Math.abs(heldMid.panX) > 0.5 || Math.abs(heldMid.panY) > 0.5, 'held establishing stays alive with subtle drift');
check(Math.abs(heldMid.panX) <= heldBoundX && Math.abs(heldMid.panY) <= heldBoundY, 'held establishing pan stays inside overscan bounds');

const pulseBefore = lifeStatePulse(-1, fps);
const pulseHit = lifeStatePulse(0, fps);
const pulsePeak = lifeStatePulse(2, fps);
const pulseAfter = lifeStatePulse(Math.round(fps * 0.4), fps);
check(pulseBefore.scale === 1 && pulseBefore.glow === 0, 'state pulse inactive before switch');
check(pulseHit.glow > 0.1, `state pulse glow peaks at switch, got glow=${pulseHit.glow}`);
check(pulsePeak.scale > 1.015 && pulsePeak.glow > 0 && pulsePeak.glow < pulseHit.glow, `state pulse bounces and decays after switch, got scale=${pulsePeak.scale} glow=${pulsePeak.glow}`);
check(pulseAfter.scale === 1 && pulseAfter.glow === 0, 'state pulse settles after window');

if (failures.length) {
  throw new Error(failures.map(item => `FAIL ${item}`).join('\n'));
}
console.log('life-motion tests passed');
