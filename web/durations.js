// Score positions still use sixteenth-note ticks. New values subdivide that tick.
const plainDurations = {w:16, h:8, q:4, e:2, s:1, t:0.5, u:0.25, v:0.125};
export const shortestTick = plainDurations.v;
export const durationTicks = Object.freeze({
  ...plainDurations,
  'w.':24, 'h.':12, 'q.':6, 'e.':3, 's.':1.5
});

export const eventPattern = /^(([A-G])((?:bb|##|b|#)?)([0-9])|R):([whqes]\.?|[tuv])$/;

export function paddingRests(ticks) {
  const rests = [];
  // Straight rests preserve the exact grid when another voice or fragment starts later.
  for (const [value, length] of Object.entries(plainDurations)) {
    while (ticks >= length) {
      rests.push('R:' + value);
      ticks -= length;
    }
  }
  return rests;
}
