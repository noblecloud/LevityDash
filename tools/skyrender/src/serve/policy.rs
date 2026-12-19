//! The host-side light cache policy of `skydraw.py` (`lightRequest`, `lightKey`, `rebakeDue`), ported value for value (Python's `round` is
//! half-to-even, `%` and `//` floor). The Qt service makes these decisions per frame in `RhiWorker._bakeLight`; so does `skyserve`.
#![allow(dead_code)]

/// The flags of `data1.w / 100000`: bit 0 the cache, bit 1 the picture stored bottom up, bit 6 the noise tile.
pub const FLAG_FLIP: i64 = 2;
/// Seconds a changed weather key waits before it bakes again.
pub const MIN_REBAKE: f64 = 15.0;
pub const JUMP_COVER: f64 = 0.25;
pub const JUMP_SUN: f64 = 2.0;
pub const WIND_BUCKET: f64 = 0.3;
pub const COVER_BUCKET: f64 = 0.1;

pub type Data = [f64; 16];

fn round(x: f64) -> i64 { x.round_ties_even() as i64 }
fn mode(d: &Data) -> i64 { ((d[12] / 100.0).floor() as i64).rem_euclid(10) }
fn flags(d: &Data) -> i64 { (d[3] / 100000.0).floor() as i64 }

/// `skydraw.lightRequest`: the frame asks for the cache (flags bit 0, shader modes 0 and 2).
pub fn light_request(d: &Data) -> bool { flags(d) & 1 == 1 && matches!(mode(d), 0 | 2) }

#[derive(Clone, Debug, PartialEq)]
pub struct Key { pub structure: [i64; 5], pub clear: Option<i64>, pub weather: [i64; 6] }

/// `skydraw.lightKey`: what a baked cache depends on, as (structure, weather).
pub fn light_key(d: &Data) -> Key {
    // structure: round(d1.x), round(d1.y), int(d1.w % 100000), flags without the flip bit, int(d4.x) % 100, and (mode 0 only) round(d1.z, 1)
    let structure = [round(d[0]), round(d[1]), d[3].rem_euclid(100000.0) as i64, flags(d) & !FLAG_FLIP, (d[12] as i64).rem_euclid(100)];
    let clear = if mode(d) == 0 { Some(round(d[2] * 10.0)) } else { None };
    let weather = [round(d[4].to_degrees() * 4.0), round(d[5].to_degrees() * 4.0), round(d[6] / WIND_BUCKET), round(d[8] / COVER_BUCKET), round(d[9] / COVER_BUCKET), round((d[11] % 2.0) / COVER_BUCKET)];
    Key { structure, clear, weather }
}

/// `skydraw.rebakeDue`: `last` is the data of the previous bake (None: never), `last_key` its key, `since` the seconds since.
pub fn rebake_due(last: Option<&Data>, d: &Data, last_key: Option<&Key>, since: f64, interval: f64, minimum: f64) -> bool {
    let (last, last_key) = match (last, last_key) { (Some(l), Some(k)) => (l, k), _ => return true };
    let key = light_key(d);
    if key.structure != last_key.structure || key.clear != last_key.clear || since > interval { return true; }
    if key.weather == last_key.weather { return false; }
    if since >= minimum { return true; }
    let covers = (8..11).map(|i| (d[i] - last[i]).abs()).fold(0.0, f64::max);
    let sun = (4..6).map(|i| (d[i] - last[i]).to_degrees().abs()).fold(0.0, f64::max);
    covers > JUMP_COVER || sun > JUMP_SUN
}

#[cfg(test)]
mod tests {
    use super::*;
    const D: Data = [640.0, 400.0, 1.3, 2550125.0, 0.0, 0.20943951023931956, -6.283185307179586, 0.6666666666666666, 0.6981449986779218, 0.0, 0.0, 0.0, 1.0, 0.07604340832281732, 0.04562604499369039, 1234.5];

    #[test]
    fn request() { assert!(light_request(&D)); let mut o = D; o[3] = 0.0; assert!(!light_request(&o)); let mut m = D; m[12] = 500.0; assert!(!light_request(&m)); }

    #[test]
    fn never_baked_or_structure_change_bakes() {
        assert!(rebake_due(None, &D, None, 0.0, 60.0, MIN_REBAKE));
        let k = light_key(&D);
        assert!(!rebake_due(Some(&D), &D, Some(&k), 5.0, 60.0, MIN_REBAKE));
        let mut v = D; v[0] = 800.0; assert!(rebake_due(Some(&D), &v, Some(&k), 1.0, 60.0, MIN_REBAKE));
        assert!(rebake_due(Some(&D), &D, Some(&k), 61.0, 60.0, MIN_REBAKE));
    }

    #[test]
    fn weather_waits_unless_it_jumps() {
        let k = light_key(&D);
        let mut w = D; w[6] += 1.0;  // the wind turns by more than a bucket
        assert_ne!(light_key(&w).weather, k.weather);
        assert!(!rebake_due(Some(&D), &w, Some(&k), 5.0, 60.0, MIN_REBAKE));
        assert!(rebake_due(Some(&D), &w, Some(&k), 15.0, 60.0, MIN_REBAKE));
        let mut c = D; c[8] += 0.3;  // a cover moved by more than 0.25
        assert!(rebake_due(Some(&D), &c, Some(&k), 5.0, 60.0, MIN_REBAKE));
        let mut s = D; s[5] += 3.0f64.to_radians();  // the sun by more than 2 degrees
        assert!(rebake_due(Some(&D), &s, Some(&k), 5.0, 60.0, MIN_REBAKE));
    }

    #[test]
    fn flip_bit_is_not_structure() { let mut a = D; a[3] += 200000.0; assert_eq!(light_key(&a).structure, light_key(&D).structure); }
}
