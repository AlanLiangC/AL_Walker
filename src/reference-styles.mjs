// The scene style changes appearance while CityNav supplies the camera and geometry.
export const referenceStyles = [
  ['daylight','自然日光',
    'Photoreal street footage in balanced daylight. Neutral white balance, natural colors, clean exposure, realistic asphalt, masonry, and vehicle paint.'],
  ['overcast','阴天柔光',
    'Photoreal street footage under a bright overcast sky. Soft diffuse light, muted neutral colors, subtle shadows, and detailed dry pavement.'],
  ['after-rain','雨后湿路',
    'Photoreal street footage just after rain. Damp dark asphalt, subtle reflections on the existing pavement, soft cloudy daylight, and realistic glass and vehicle paint.'],
  ['morning-mist','清晨薄雾',
    'Photoreal street footage in cool early morning light. Thin mist softens distant buildings, with clear nearby pavement, road users, and markings.'],
  ['midday','正午硬光',
    'Photoreal street footage on a clear dry day at noon. Bright direct sun, short defined shadows, and fine detail in the existing road and sidewalk surfaces.'],
  ['golden-hour','金色夕照',
    'Photoreal street footage in late afternoon. Warm low sunlight, long soft-edged shadows, restrained golden highlights, and natural surface colors.'],
  ['blue-hour','蓝调暮色',
    'Photoreal street footage during blue hour. Cool twilight and soft contrast, with subtle warm light on existing windows and readable street detail.'],
  ['rainy-night','街灯雨夜',
    'Photoreal street footage at night after steady rain. Wet pavement reflects nearby streetlights, with controlled glare and clearly exposed nearby objects.'],
  ['light-snow','冬日薄雪',
    'Photoreal winter street footage in cold diffuse daylight. A light dusting of snow along existing curbs and exposed surfaces, with visible pavement edges and lane markings.'],
  ['dry-night','暖色夜街',
    'Photoreal dry urban street at night. Warm street lighting, dark but readable shadows, matte dry asphalt, and realistic highlights on glass and metal.'],
];

const lookTerms=[
  ['rainy-night',/雨夜|night.{0,20}rain|rain.{0,20}night/i],
  ['light-snow',/雪|snow/i],
  ['morning-mist',/雾|mist|fog/i],
  ['after-rain',/湿路|雨后|wet pavement|after rain/i],
  ['golden-hour',/夕照|黄昏|日落|golden hour|sunset/i],
  ['blue-hour',/暮色|蓝调|blue hour|twilight/i],
  ['midday',/正午|中午|midday|noon/i],
  ['overcast',/阴天|阴云|overcast|cloudy/i],
  ['dry-night',/夜|night/i],
  ['daylight',/白天|日光|晴|daylight|sunny/i],
];

export function resolveRtxLook(value) {
  const text=value.trim();
  return referenceStyles.find(([id,label,prompt])=>[id,label,prompt].includes(text))?.[0]??
    lookTerms.find(([,terms])=>terms.test(text))?.[0];
}
