// Score positions use sixteenth-note ticks. Half ticks keep dotted sixteenths exact.
export const durationTicks = Object.freeze({
  w:16, h:8, q:4, e:2, s:1, t:0.5,
  'w.':24, 'h.':12, 'q.':6, 'e.':3, 's.':1.5
});

export const eventPattern = /^(([A-G])((?:bb|##|b|#)?)([0-9])|R):([whqes]\.?|t)$/;

export function paddingRests(ticks) {
  const rests = [];
  // A thirty-second rest can fill the gap after a dotted sixteenth in an eighth slot.
  for (const value of ['w', 'h', 'q', 'e', 's', 't']) {
    while (ticks >= durationTicks[value]) {
      rests.push('R:' + value);
      ticks -= durationTicks[value];
    }
  }
  return rests;
}
