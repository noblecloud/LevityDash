#version 440
// One snowflake (glass_quick/Precipitation.qml); flakes.vert says where it is and how it lies. Shapes are baked (precip_atlas.png,
// devtools/make_precip_atlas.py): red is where the flake is, blue how thick.
layout(location = 0) in vec4 place;
layout(location = 1) in vec4 look;
layout(location = 2) in vec4 light;
layout(location = 3) in vec4 cast_;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	float count;    // flakes in the mesh
	vec2 viewSize;
	vec4 color;     // the sky's light
	vec2 aim;       // the way the snow goes: cosine and sine of its angle from straight down, + to the right
	float white;    // how heavily it snows, 0..1
	float night;
	float quality;
	float seed;
	float dry;      // 0 wet snow near freezing, 1 dry snow in hard frost: which kinds fall
	float gale;     // 0 an ordinary fall .. 1 a blizzard
	float pace;     // how fast the snow goes, 1 a lazy fall
	float fallen;   // time * pace, added up as the pace changes
	float swing;    // how much quicker the flakes tumble in a strong wind, 1 in an ordinary fall
	float swung;    // time * swing, added up as it changes
	float shutter;  // seconds a flake's movement is smeared over
	float grain;    // pixels drawn per logical px
};

layout(binding = 1) uniform sampler2D atlas;

void main() {
	vec2 d = place.xy, cs = place.zw;
	float smear = cast_.w;
	vec2 e = vec2((d.x * cs.x + d.y * cs.y) * cast_.z, d.y * cs.x - d.x * cs.y);
	float in_ = 1.0 - smoothstep(0.90, 1.0, max(dot(d, d), dot(e, e)));
	vec2 uv = clamp(e * 0.5 + 0.5, 0.0, 1.0), up = clamp(uv - cast_.xy, 0.0, 1.0);
	vec3 t = textureLod(atlas, (look.xy + uv) * vec2(0.125, 0.25), look.z + smear).rgb;
	// how the light falls on its lumps
	float relief = 0.0;
	if (smear < 0.6) relief = clamp((t.b - textureLod(atlas, (look.xy + up) * vec2(0.125, 0.25), look.z + 0.5).b) * 2.0, -0.12, 1.0) * t.r * (1.0 - smear / 0.6);
	// a hard edge: the fluff around a clump is there in the atlas only so that this has something to cut
	float body = smoothstep(0.26 - 0.2 * smear, 0.70 + 0.2 * smear, t.r) * in_;
	// the ends of a streak are soft, and its light is spread over its length
	body *= mix(1.0, 1.0 - d.y * d.y, min(1.0, 1.6 * smear)) * mix(1.0, 0.55, smear);
	float a = clamp(min(1.0, body * (0.84 + 0.30 * t.b)) * light.a, 0.0, 1.0) * qt_Opacity;
	fragColor = vec4(min(light.rgb * (1.0 + look.w * relief), vec3(1.0)) * a, a);
}
