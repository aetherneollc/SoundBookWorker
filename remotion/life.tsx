import React from 'react';
import {AbsoluteFill, Easing, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {lifeFocusCoordinate, lifePlatePlacement, plateAspect, type LifeFrameFocus, type LifePlateBounds} from './life-framing';

export type LifeMeta = {
  age_label?: string;
  stage_index?: number;
  is_stage_start?: boolean;
  mood?: string;
  shot_kind?: 'archive' | 'illustration' | 'reconstruction' | 'diagram' | 'simulation';
  disclosure?: 'archive' | 'reconstruction' | 'illustrative' | 'simulation';
  text_layer?: string;
  motion?: 'push' | 'hold' | 'cut' | 'state';
  after_src?: string;
  after_asset_id?: string;
  transition?: 'cut' | 'dissolve';
  change_at?: number;
  state_before?: string;
  state_after?: string;
  focus_x?: number;
  focus_y?: number;
  framing?: 'wide' | 'medium' | 'close';
  plate?: LifePlateBounds;
  after_plate?: LifePlateBounds;
};

type LifeFrame = {src: string; duration: number; index: number; life?: LifeMeta};

const lifeFont = '"Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", sans-serif';
const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;
const moodAccent: Record<string, string> = {
  hopeful: '#d3923a', warm: '#c9843c', joyful: '#d39a3a', calm: '#c49a6a',
  quiet: '#b08a64', melancholy: '#a6846a', sad: '#9a7b68', tense: '#b56a48',
};

const mix = (frame: number, start: number, end: number, from: number, to: number) =>
  interpolate(frame, [start, Math.max(start + 1, end)], [from, to], clamp);

const disclosureCopy: Record<string, string> = {
  archive: '档案', reconstruction: '情景重现', illustrative: '示意', simulation: '演示',
};

const localizedDisclosure: Record<string, Record<string, string>> = {
  en: {archive: 'Archive', reconstruction: 'Dramatization', illustrative: 'Illustration', simulation: 'Simulation'},
  ja: {archive: '資料映像', reconstruction: '再現', illustrative: 'イメージ', simulation: 'シミュレーション'},
  ko: {archive: '기록 자료', reconstruction: '재연', illustrative: '예시', simulation: '시뮬레이션'},
};

const portraitFont = 'Inter, "Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif';
const portraitBase = 'linear-gradient(145deg, #39516c, #272b42 65%, #3a3447)';

const PortraitStill = ({src, plate, focus, width, height, fit}: {src: string; plate?: LifePlateBounds;
  focus: LifeFrameFocus; width: number; height: number; fit: 'cover' | 'contain'}) => {
  if (!plate) return <Img src={staticFile(src)} style={{position: 'absolute', inset: 0, width, height, objectFit: fit,
    objectPosition: `${focus.x * 100}% ${focus.y * 100}%`}} />;
  const placement = lifePlatePlacement(plate, {width, height}, focus, fit);
  return <div style={{position: 'absolute', overflow: 'hidden', ...placement.clip}}>
    <Img src={staticFile(src)} style={{position: 'absolute', display: 'block', ...placement.image}} />
  </div>;
};

const PortraitPlate = ({src, plate, focus, width, height, preserve}: {src: string; plate?: LifePlateBounds;
  focus: LifeFrameFocus; width: number; height: number; preserve: boolean}) => {
  if (!preserve) return <AbsoluteFill style={{background: portraitBase}}>
    <PortraitStill src={src} plate={plate} focus={focus} width={width} height={height} fit="cover" />
  </AbsoluteFill>;
  const contentWidth = Math.round(width * .82);
  const contentHeight = Math.round(height * .50);
  return <AbsoluteFill style={{background: portraitBase}}>
    <AbsoluteFill style={{transform: 'scale(1.10)', filter: `blur(${Math.round(width * .065)}px) saturate(.82)`}}>
      <PortraitStill src={src} plate={plate} focus={focus} width={width} height={height} fit="cover" />
    </AbsoluteFill>
    <AbsoluteFill style={{background: 'linear-gradient(155deg, #23344d66, #15192226 45%, #23284770)'}} />
    <div style={{position: 'absolute', left: width * .06, top: height * .218, width: contentWidth, height: contentHeight,
      filter: 'drop-shadow(0 14px 38px #0d142369)'}}>
      <PortraitStill src={src} plate={plate} focus={focus} width={contentWidth} height={contentHeight} fit="contain" />
    </div>
  </AbsoluteFill>;
};

const PortraitLabel = ({text, width, height, low = false}: {text: string; width: number; height: number; low?: boolean}) =>
  <div style={{position: 'absolute', left: width * .073, right: width * .19, top: height * (low ? .206 : .133),
    fontFamily: portraitFont, pointerEvents: 'none'}}>
    <div style={{display: 'inline-block', maxWidth: '100%', boxSizing: 'border-box', color: '#fffaf2', background: '#101827cc',
      padding: `${Math.round(width * .013)}px ${Math.round(width * .023)}px`, borderRadius: Math.round(width * .015),
      borderLeft: `${Math.round(width * .004)}px solid #fed58d`, fontSize: Math.round(width * .036), fontWeight: 720,
      lineHeight: 1.25, overflowWrap: 'anywhere', textWrap: 'balance'}}>{text}</div>
  </div>;

// An explicit motion wins. diagram and archive are the defaults when motion is absent.
const lifeMotion = (life?: LifeMeta): 'push' | 'hold' | 'cut' | 'state' => {
  const motion = life?.motion;
  if (motion === 'push' || motion === 'hold' || motion === 'cut' || motion === 'state') return motion;
  if (life?.shot_kind === 'diagram') return 'cut';
  if (life?.shot_kind === 'archive') return 'hold';
  return 'push';
};

export const LifeIntro = ({title, introFrames}: {title: string; introFrames: number}) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const story = title.replace(/^第\s*\d+\s*[集話话]\s*[｜|·:：\-—]?\s*/u, '')
    .replace(/^Episode\s+\d+\s*[｜|·:：\-—]?\s*/iu, '').trim();
  const heading = story || title;
  const fadeInEnd = Math.min(Math.round(fps * 0.9), Math.max(1, introFrames - 1));
  const fadeOutStart = Math.max(fadeInEnd, introFrames - Math.round(fps * 0.7));
  const fadeIn = interpolate(frame, [0, fadeInEnd], [0, 1], {easing: Easing.out(Easing.cubic), ...clamp});
  const fadeOut = interpolate(frame, [fadeOutStart, Math.max(fadeOutStart + 1, introFrames)], [1, 0], {easing: Easing.in(Easing.cubic), ...clamp});
  const fontSize = Math.min(height * 0.072, width * 0.76 / Math.max(6, heading.length) * 1.35);
  return <AbsoluteFill style={{overflow: 'hidden', opacity: fadeIn * fadeOut, fontFamily: lifeFont,
    background: 'radial-gradient(ellipse at 50% 36%, #f0c89a 0%, #d4925a 26%, #8a4a30 58%, #24160f 100%)'}}>
    {Array.from({length: 18}, (_, i) => {
      const x = (i * 149 + 36) % width;
      const rise = (frame * 0.35 + i * 47) % (height + 60);
      return <div key={i} style={{position: 'absolute', left: x + Math.sin(frame / (46 + i) + i) * 16,
        top: height - rise, width: i % 5 === 0 ? 5 : 2.5, height: i % 5 === 0 ? 5 : 2.5, borderRadius: '50%',
        background: i % 2 ? '#ffe7c2' : '#ffd7a4', opacity: 0.16 + 0.18 * Math.sin(frame / 30 + i)}} />;
    })}
    <div style={{position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center',
      transform: `translateY(${(1 - fadeIn) * 24}px)`}}>
      <div style={{width: width * 0.72, maxWidth: width * 0.78, padding: `${height * 0.07}px ${width * 0.06}px`,
        borderRadius: 28, textAlign: 'center', color: '#3a2416',
        background: 'linear-gradient(180deg, rgba(255,248,236,0.97), rgba(255,232,206,0.94))',
        boxShadow: '0 28px 70px rgba(40, 16, 6, 0.28), inset 0 1px 0 rgba(255,255,255,0.72)',
        transform: `translateY(${Math.sin(frame / 52) * 4}px)`}}>
        <div style={{width: width * 0.07, height: 2, margin: '0 auto 22px', background: '#c4843c', borderRadius: 2}} />
        <div style={{fontSize, fontWeight: 700, lineHeight: 1.4, letterSpacing: 0.5}}>{heading}</div>
      </div>
    </div>
  </AbsoluteFill>;
};

const AgeMark = ({life, stageStart, frame, fps, width, height}: {life: LifeMeta; stageStart: boolean; frame: number; fps: number; width: number; height: number}) => {
  const enter = stageStart ? spring({frame, fps, config: {damping: 18, stiffness: 72, mass: 1}}) : 1;
  const hold = Math.round(fps * 2);
  const settleDur = Math.max(1, Math.round(fps * 0.7));
  const settled = stageStart
    ? interpolate(frame, [hold, hold + settleDur], [0, 1], {easing: Easing.inOut(Easing.cubic), ...clamp})
    : 1;
  const accent = moodAccent[life.mood || ''] || '#c4843c';
  const fontSize = mix(settled, 0, 1, height * 0.084, height * 0.031);
  const padY = mix(settled, 0, 1, 16, 6);
  const padX = mix(settled, 0, 1, 24, 13);
  const radius = mix(settled, 0, 1, 18, 999);
  return <div style={{position: 'absolute', left: width * 0.055, top: height * 0.062, opacity: enter,
    transform: `translateY(${(1 - enter) * 18}px) scale(${0.96 + enter * 0.04})`, transformOrigin: 'left top'}}>
    <div style={{display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-start',
      padding: `${padY}px ${padX}px`, borderRadius: radius, color: '#3f2a1c', fontFamily: lifeFont,
      background: 'rgba(255, 246, 232, 0.92)', border: '1px solid rgba(176, 122, 64, 0.42)',
      boxShadow: '0 12px 32px rgba(48, 24, 8, 0.18), inset 0 1px 0 rgba(255,255,255,0.65)'}}>
      <div style={{fontSize, fontWeight: 700, lineHeight: 1, letterSpacing: 0.6, whiteSpace: 'nowrap'}}>{life.age_label}</div>
      <div style={{width: mix(settled, 0, 1, Math.min(112, width * 0.1), 0), height: mix(settled, 0, 1, 2, 0),
        marginTop: mix(settled, 0, 1, 10, 0), background: accent, opacity: 1 - settled, borderRadius: 2}} />
    </div>
  </div>;
};

const DisclosureChip = ({label, width, height, editorial}: {label: string; width: number; height: number; editorial: boolean}) => {
  if (editorial) return <div style={{position: 'absolute', left: width * .073, top: height * .094,
    color: '#fffaf2', background: '#101827b8', padding: `${Math.round(width * .008)}px ${Math.round(width * .014)}px`,
    fontFamily: portraitFont, fontSize: Math.round(width * .024), fontWeight: 650, borderRadius: Math.round(width * .012),
    pointerEvents: 'none'}}>{label}</div>;
  const vertical = height > width;
  return <div style={{position: 'absolute', right: vertical ? width * 0.08 : width * 0.055, top: height * 0.062,
    padding: '4px 10px', borderRadius: 999, color: '#5a3d28', fontFamily: lifeFont, fontWeight: 700,
    fontSize: Math.max(13, Math.round(height * 0.018)), letterSpacing: 0.6, pointerEvents: 'none',
    background: 'rgba(255, 246, 232, 0.9)', border: '1px solid rgba(176, 122, 64, 0.38)',
    boxShadow: '0 6px 16px rgba(48, 24, 8, 0.12)'}}>{label}</div>;
};

// Centered in the upper half of the middle third. A vertical frame keeps the block
// inside the central 80% width, which ends well above the caption safe area.
const TextLayer = ({text, width, height, top}: {text: string; width: number; height: number; top?: number}) => {
  const vertical = height > width;
  const side = vertical ? width * 0.1 : width * 0.14;
  const fontSize = Math.max(vertical ? 22 : 28, Math.round(height * (vertical ? 0.044 : 0.05)));
  return <div style={{position: 'absolute', left: side, right: side, top: top ?? height / 3, height: height / 6,
    display: 'flex', alignItems: 'center', justifyContent: 'center', pointerEvents: 'none'}}>
    <div style={{width: '100%', maxWidth: '100%', padding: `${Math.round(fontSize * 0.28)}px ${Math.round(fontSize * 0.7)}px`,
      borderRadius: 16, color: '#3a2416', fontFamily: lifeFont, fontWeight: 700, fontSize, lineHeight: 1.28,
      textAlign: 'center', letterSpacing: 0.2, background: 'rgba(255, 248, 236, 0.92)',
      boxShadow: '0 12px 28px rgba(48, 24, 8, 0.16)',
      display: '-webkit-box', WebkitBoxOrient: 'vertical', WebkitLineClamp: 2, overflow: 'hidden'}}>{text}</div>
  </div>;
};

// `lead` is the overlap during which the previous shot is still underneath.
// Fading this plate from 0 to 1 is the top half of a real crossfade — no flash, no scanline.
export const LifeShot = ({shot, prevShot, lead, width, height, language, editorial}: {shot: LifeFrame; prevShot?: LifeFrame;
  lead: number; width: number; height: number; language: string; editorial: boolean}) => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const life = shot.life;
  const portrait = height > width;
  const requested = lifeMotion(life);
  const afterSrc = requested === 'state' && life?.after_src ? life.after_src : '';
  const stateBefore = life?.state_before?.trim() || '';
  const stateAfter = life?.state_after?.trim() || '';
  const stateCard = requested === 'state' && !afterSrc && Boolean(stateBefore) && Boolean(stateAfter) && stateBefore !== stateAfter;
  const motion = requested === 'state' && !afterSrc ? (stateCard ? 'hold' : 'push') : requested;
  let scale = 1;
  let panX = 0;
  let panY = 0;
  if (motion === 'push') {
    const zoomIn = shot.index % 2 === 0;
    const span = Math.max(1, shot.duration + Math.max(0, lead) - 1);
    const p = interpolate(frame, [0, span], [0, 1], {easing: Easing.inOut(Easing.sin), ...clamp});
    scale = zoomIn ? mix(p, 0, 1, 1.03, 1.10) : mix(p, 0, 1, 1.10, 1.03);
    const drift = zoomIn ? 1 : -1;
    panX = drift * mix(p, 0, 1, -width * 0.004, width * 0.004) + Math.sin(frame / (fps * 4.5) + shot.index) * width * 0.0012;
    panY = (zoomIn ? 1 : -1) * mix(p, 0, 1, height * 0.003, -height * 0.003) + Math.cos(frame / (fps * 5.2) + shot.index) * height * 0.001;
    if (portrait) {
      const endScale = life?.framing === 'close' ? 1.055 : life?.framing === 'wide' ? 1.10 : 1.08;
      scale = zoomIn ? mix(p, 0, 1, 1.02, endScale) : mix(p, 0, 1, endScale, 1.02);
    }
  } else if (motion === 'hold') {
    scale = 1.01;
    panX = Math.sin(frame / (fps * 8) + shot.index) * width * 0.0008;
    panY = Math.cos(frame / (fps * 9.5) + shot.index) * height * 0.0005;
  }
  const fade = lead > 0
    ? interpolate(frame, [0, lead], [0, 1], {easing: Easing.inOut(Easing.sin), ...clamp})
    : 1;
  // A paired plate switches on the action. A cut is one frame; a dissolve is a short crossfade.
  const shotSpan = Math.max(1, shot.duration - 1);
  const changeAt = Math.min(0.92, Math.max(0.08, life?.change_at ?? 0.45));
  const actionFrame = Math.round(changeAt * shotSpan);
  const dissolveHalf = Math.max(1, Math.round(fps * .075));
  const afterOpacity = !afterSrc ? 0
    : life?.transition === 'dissolve'
      ? mix(frame - lead, Math.max(0, actionFrame - dissolveHalf), Math.min(shotSpan, actionFrame + dissolveHalf), 0, 1)
      : frame - lead >= actionFrame ? 1 : 0;
  const stageStart = !!life && (life.is_stage_start ?? prevShot?.life?.stage_index !== life.stage_index);
  // The incoming plate fades in over `lead` while the previous shot is still mounted.
  // The age mark sits outside that fade, so it waits until the dissolve ends — otherwise
  // the old corner badge and the new large age card stack in the same spot.
  const badgeFrame = Math.max(0, frame - lead);
  const ageLabel = life?.age_label?.trim() || '';
  const chip = life?.disclosure ? (localizedDisclosure[language.split('-')[0]] ?? disclosureCopy)[life.disclosure] : '';
  const portraitChip = [ageLabel, chip].filter(Boolean).join(' · ');
  const textLayer = life?.text_layer?.trim() || '';
  const stateText = stateCard ? (frame - lead < actionFrame ? stateBefore : stateAfter) : '';
  const focus = {x: lifeFocusCoordinate(life?.focus_x, .5), y: lifeFocusCoordinate(life?.focus_y, .46)};
  const retainContext = life?.shot_kind === 'archive' || life?.shot_kind === 'diagram' || life?.shot_kind === 'simulation' || life?.framing === 'wide';
  const canvasRatio = width / height;
  const losesContext = (plate?: LifePlateBounds) => plate && Math.min(plateAspect(plate) / canvasRatio, canvasRatio / plateAspect(plate)) < .72;
  const preserve = Boolean(retainContext && (losesContext(life?.plate) || (afterSrc && losesContext(life?.after_plate))));
  const portraitStyle = preserve ? {} : {transform: `translate(${panX}px, ${panY}px) scale(${scale})`};
  const framed = {
    width: '100%', height: '100%', objectFit: 'cover' as const, transformOrigin: 'center center' as const,
    transform: `translate(${panX}px, ${panY}px) scale(${scale})`,
    filter: 'saturate(1.06) contrast(1.03) sepia(0.06) brightness(0.98)',
  };
  return <AbsoluteFill style={{overflow: 'hidden'}}>
    <AbsoluteFill style={{opacity: fade}}>
      {portrait ? <AbsoluteFill style={portraitStyle}>
        <PortraitPlate src={shot.src} plate={life?.plate} focus={focus} width={width} height={height} preserve={preserve} />
        {afterSrc && <AbsoluteFill style={{opacity: afterOpacity}}>
          <PortraitPlate src={afterSrc} plate={life?.after_plate} focus={focus} width={width} height={height} preserve={preserve} />
        </AbsoluteFill>}
      </AbsoluteFill> : <>
        <Img src={staticFile(shot.src)} style={framed} />
        {afterSrc && <Img src={staticFile(afterSrc)} style={{...framed, position: 'absolute', inset: 0, opacity: afterOpacity}} />}
        <div style={{position: 'absolute', inset: 0, pointerEvents: 'none',
          background: 'radial-gradient(ellipse at 50% 46%, rgba(48, 24, 12, 0) 58%, rgba(36, 18, 8, 0.28) 100%)'}} />
      </>}
      <div style={{position: 'absolute', left: 0, right: 0, bottom: 0, height: '34%', pointerEvents: 'none',
        background: portrait ? 'linear-gradient(to top, #13192425 0%, #13192438 42%, transparent 100%)'
          : 'linear-gradient(to top, rgba(42, 22, 12, 0.5) 0%, rgba(42, 22, 12, 0.14) 46%, rgba(42, 22, 12, 0) 100%)'}} />
    </AbsoluteFill>
    {!editorial && life && ageLabel && frame >= lead &&
      <AgeMark life={life} stageStart={stageStart} frame={badgeFrame} fps={fps} width={width} height={height} />}
    {frame >= lead && (editorial ? portraitChip && <DisclosureChip label={portraitChip} width={width} height={height} editorial />
      : chip && <DisclosureChip label={chip} width={width} height={height} editorial={false} />)}
    {textLayer && frame >= lead && (editorial ? <PortraitLabel text={textLayer} width={width} height={height} />
      : <TextLayer text={textLayer} width={width} height={height} />)}
    {stateText && frame >= lead && (editorial ? <PortraitLabel text={stateText} width={width} height={height} low={Boolean(textLayer)} />
      : <TextLayer text={stateText} width={width} height={height} top={textLayer ? height * 0.5 : height / 3} />)}
  </AbsoluteFill>;
};
