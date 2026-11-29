import town10 from './native-city-map.mjs';
import otherMaps from './native-extra-maps.mjs';

export const nativeMaps = new Map([town10, ...otherMaps].map(map => [map.nativeMap, map]));
export const nativeMapFor = name => name ? nativeMaps.get(name) : town10;
