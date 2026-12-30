// Pure argument validation for film.mjs; no browser or filesystem access.
const NUMBER = /^-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
const jsString = (value) => JSON.stringify(value).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');

export function coordinates(value) {
  if (typeof value !== 'string') return null;
  const parts = value.split(',');
  if (parts.length !== 3 || parts.some((p) => !NUMBER.test(p.trim()))) return null;
  const xyz = parts.map((p) => Number(p.trim()));
  return xyz.every(Number.isFinite) ? xyz : null;
}

export function spotExpression(value, names) {
  if (typeof value === 'string' && names.includes(value)) {
    const key = jsString(value);
    return `(PAGE.walker.meta.sitAnchors.find((q) => q.id === ${key}) ?? PAGE.walker.meta.places[${key}])`;
  }
  const xyz = coordinates(value);
  if (xyz) return JSON.stringify(xyz);
  throw new Error(`"${value}" is no place, seat, or x,y,z coordinate. There are: ${names.join(', ')}`);
}
