#version 440
// One snowflake (glass_quick/Precipitation.qml); flakes.vert says where it is and how it lies. Shapes are baked (precip_atlas.png,
// devtools/make_precip_atlas.py): red is where the flake is, blue how thick.
layout(location = 0) in vec4 place;
layout(location = 1) in vec4 look;
layout(location = 2) in vec4 light;
layout(location = 3) in vec4 cast_;
layout(location = 4) in float loose_;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	float count;    // flakes in the mesh
	vec2 viewSize;
	vec4 color;     // the sky's light
	vec2 going;     // how fast the snow goes, across and down
	vec2 gone;      // and how far it has come: `going` added up over time
	vec2 strewn;    // the same times `spread`
	float white;    // how heavily it snows, 0..1
	float night;
	float quality;
	float seed;
	float dry;      // 0 wet snow near freezing, 1 dry snow in hard frost: which kinds fall
	float gale;     // 0 an ordinary fall .. 1 a blizzard
	float run;      // how far it has come along its way, bends and all
	float spread;   // how much the flakes' headings differ, radians
	float swells;   // how strongly the air bends their ways, 1 as it comes
	float flutter;  // how much they flutter in light wind, 1 as it comes
	float size;     // of the flakes, 1 as they come
	float swing;    // how quickly the flakes roll over, 1 in an ordinary fall
	float swung;    // time * swing, added up as it changes
	float shutter;  // seconds a flake's movement is smeared over
	float grain;    // pixels drawn per logical px
	float dof;      // depth of field: 0 all sharp, 1 slight
};

layout(binding = 1) uniform sampler2D atlas;

// Where a flake is and isn't, `d` being -1..1 over it.
float cut(vec2 d, float lod, float smear, out vec2 uv, out vec3 t) {
	vec2 e = vec2((d.x * place.z + d.y * place.w) * cast_.z, d.y * place.z - d.x * place.w);
	uv = clamp(e * 0.5 + 0.5, 0.0, 1.0);
	t = textureLod(atlas, (look.xy + uv) * vec2(0.125, 0.25), lod).rgb;
	// a hard edge: the fluff around a clump is there in the atlas only so that this has something to cut
	return smoothstep(0.26 - 0.2 * smear, 0.70 + 0.2 * smear, t.r) * (1.0 - smoothstep(0.90, 1.0, max(dot(d, d), dot(e, e))));
}

void main() {
	vec2 d = place.xy, uv;
	float smear = cast_.w;
	vec3 t;
	float body = cut(d, look.z + smear, smear, uv, t);
	if (loose_ > 0.01) {
		// Out of focus: each point of it is spread over a small disc, so its outline goes soft and its middle stays solid.
		float lod = max(look.z + smear, log2(max(1.0, 40.0 * loose_)));
		vec2 at, o = vec2(loose_, loose_ * (1.0 - smear));
		vec3 u, all = t * body;
		float sum = body, one;
		for (int i = 0; i < 12; i++) {
			float a = 2.39996 * float(i);
			one = cut(d + o * sqrt((float(i) + 1.0) / 12.0) * vec2(cos(a), sin(a)), lod, smear, at, u);
			sum += one;
			all += u * one;
		}
		t = all / max(sum, 0.001);
		body = sum / 13.0;
	}
	// how the light falls on its lumps
	float relief = 0.0;
	vec2 up = clamp(uv - cast_.xy, 0.0, 1.0);
	if (smear < 0.6) relief = clamp((t.b - textureLod(atlas, (look.xy + up) * vec2(0.125, 0.25), look.z + 0.5).b) * 2.0, -0.12, 1.0) * t.r * (1.0 - smear / 0.6) / (1.0 + 6.0 * loose_);
	// the ends of a streak are soft, and its light is spread over its length
	body *= mix(1.0, max(0.0, 1.0 - d.y * d.y), min(1.0, 1.6 * smear)) * mix(1.0, 0.55, smear);
	float a = clamp(min(1.0, body * (0.84 + 0.30 * t.b)) * light.a, 0.0, 1.0) * qt_Opacity;
	fragColor = vec4(min(light.rgb * (1.0 + look.w * relief), vec3(1.0)) * a, a);
}
