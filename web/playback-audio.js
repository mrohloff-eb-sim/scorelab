// The score clock counts sixteenths. Both melody and harmony use this same Web Audio origin.
import {performanceClock} from './expression.js';
const pitchOffsets = {C:0, D:2, E:4, F:5, G:7, A:9, B:11};

function melodyMidi(pitch) {
  const [, letter, accidental, octave] = /^([A-G])([#b]*)(\d)$/.exec(pitch);
  const alter = [...accidental].reduce((n, sign) => n + (sign === '#' ? 1 : -1), 0);
  return 12 * (Number(octave) + 1) + pitchOffsets[letter] + alter;
}

function tone(context, destination, midi, when, seconds, peak, accompaniment) {
  const oscillator = context.createOscillator(), envelope = context.createGain();
  oscillator.frequency.value = 440 * 2 ** ((midi - 69) / 12);
  oscillator.type = accompaniment ? 'sine' : 'triangle';
  envelope.gain.setValueAtTime(0.0001, when);
  // At fast tempos even the attack must fit inside the shortest written notes.
  const attack = Math.min(accompaniment ? .025 : .012, seconds / 2);
  envelope.gain.exponentialRampToValueAtTime(peak, when + attack);
  if (accompaniment) {
    // Keep the chord audible until its written change; a short release avoids clicks.
    envelope.gain.setValueAtTime(peak, when + seconds - Math.min(.055, seconds / 4));
  }
  envelope.gain.exponentialRampToValueAtTime(.0001, when + seconds * (accompaniment ? 1 : .94));
  oscillator.connect(envelope);
  envelope.connect(destination);
  oscillator.start(when);
  oscillator.stop(when + seconds);
}

export function schedulePerformance(context, performance, voicings, chordBus) {
  const origin = context.currentTime + .04;
  const secondsAt = performanceClock(performance);
  for (const {pitch, pitches, start, ticks} of performance.melody) {
    for (const sounding of pitches || [pitch]) {
      if (sounding === 'R') continue;
      tone(context, context.destination, melodyMidi(sounding), origin + secondsAt(start),
        (secondsAt(start + ticks) - secondsAt(start)), .16, false);
    }
  }
  for (const {symbols, start, ticks} of performance.harmony) {
    // Voices may print the same symbol or share chord tones. Sound each MIDI pitch once.
    const pitches = new Set(symbols.flatMap(symbol => voicings.get(symbol)));
    const level = .15 / pitches.size;
    for (const midi of pitches) {
      tone(context, chordBus, midi, origin + secondsAt(start), (secondsAt(start + ticks) - secondsAt(start)), level, true);
    }
  }
  return origin + secondsAt(performance.duration);
}
