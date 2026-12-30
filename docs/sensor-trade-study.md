# Sensor trade study

What to carry so that position can be computed at night, without GNSS, within 500 g.
Weights are from manufacturer or distributor pages read on 2026-12-22 and must be
confirmed on the current datasheet before buying. "Allowance" marks our own estimate.

**The models were compared again on 2026-12-30, with newer datasheets: [which sensors to buy](sensor-choice.md).** Where they differ, that page holds.

## Options

| Sensor | Works at night | What it gives | Weight | Cost class | Jetson fit | Verdict |
|---|---|---|---|---|---|---|
| Uncooled LWIR camera, 640x512 | Yes, needs no light | Images to match to a map and to each other | Core from 7.5 g without lens ([Boson family][boson]) | High | USB or CSI, low data rate | **Primary** |
| Laser altimeter, 500 m class | Yes | Height above ground; terrain profile | 10.7 g without cables ([GRF-500][grf]) | Medium | UART / I2C | **Primary** |
| IMU with raw rates and a start attitude | Yes | Motion between frames; roll, pitch, heading | About 13-15 g ([VN-100 Rugged][vn]) | Medium | UART | **Primary** |
| Barometer | Yes | Height between altimeter readings | A few grams, or inside the IMU | Low | I2C | **Primary** |
| Event camera | Partly: rated from 5 lux, cutoff 0.08 lux ([EVK4][evk]); a moonless rural night is darker than that | Motion without blur | 40 g without lens | High | USB 3, high data rate | Later, for lit sites |
| Low-light visible camera | Needs moon or street light | Images closer to satellite maps | 30-100 g (allowance) | Low-medium | USB / CSI | Optional second camera |
| Radar altimeter | Yes, and through fog and smoke | Height above ground | 100 g or more at 500 m (allowance) | High | UART / CAN | Fallback if fog matters |
| Scanning lidar | Yes | 3D terrain | Typically over the budget with 500 m range | Very high | Ethernet, heavy | Rejected on weight and cost |

## Selected set

| Item | Weight |
|---|---|
| LWIR 640x512 core | 10 g |
| Wide lens (95 deg class) | 50 g (allowance) |
| Laser altimeter, 500 m | 11 g |
| IMU / AHRS with magnetometer and barometer | 15 g |
| Vibration-isolated mount, housing, cables, sync board | 150 g (allowance) |
| **Total** | **about 236 g of 500 g** |

The Jetson is computing, not a sensor, so it is not counted. The problem statement does not
say which way that goes; confirm it with the customer.

## Points to settle before buying

1. **Lens.** The simulator uses the centre 60 deg square of the view. A 95 deg lens cropped
   gives that. A 50 deg lens sees only about 41 deg across its short side, which is smaller
   than the ground patch the matcher uses below about 260 m.
2. **Altimeter margin.** 500 m is the laser's rated limit on a 40 % reflective target in
   clear air, and the flight envelope also ends at 500 m. Wet or dark ground will return less.
   Test it, or fly lower.
3. **Attitude error.** The VN-100 is rated 0.5 deg RMS in pitch and roll when static and
   1.0 deg when moving. One degree at 480 m moves the matched point by 8.4 m, nearly the
   whole 10 m budget, and a first version that trusted the unit's attitude failed for this
   reason. The filter now uses that attitude only to start and works out its own from the raw
   gyros, so choose the IMU on **accelerometer bias** (tilt error is about bias / g: 0.03 m/s^2
   gives 0.2 deg) and gyro drift, and check that it outputs raw rates.
4. **Shutter.** Uncooled cameras close a shutter for a fraction of a second to recalibrate.
   Trigger it on straight flight, not in turns.
5. **Fog.** LWIR sees through smoke and thin haze, not thick fog or cloud.
6. **Export rules.** Fast thermal cores can need an export licence. The method needs only
   5 frames a second, so a 9 Hz export version is enough.

[boson]: https://oem.flir.com/en-ca/products/boson/
[grf]: https://www.mouser.in/en/new/lightware-lidar/lightware-grf-500-laser-rangefinder/
[vn]: https://www.vectornav.com/products/VN-100
[evk]: https://www.prophesee.ai/wp-content/uploads/2026/03/EVK4-HD-Prophesee-Evaluation-Kit-Brief-2026.pdf
