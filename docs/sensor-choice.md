# Which sensors to buy

Compared 2026-12-30. Follows the [trade study](sensor-trade-study.md), which chose the kinds of sensor; this chooses the models.
"Datasheet" means the maker's own document was read. "Listing" means a shop page or search result, which may be out of date.
**Nothing has been bought, and no quotation has been asked for.**

## Recommended set

| | Model | Weight | Price seen | Seen where |
|---|---|---|---|---|
| Thermal camera | Teledyne FLIR Boson+ 640, 95 degree lens (22640AS95), with shutter | 20 g with lens | $4,874 to 5,848 | Datasheet; listing for the price |
| Motion sensor and barometer | Xsens MTi-630 | 8.9 g | $1,195 to 1,380 | Datasheet; listing for the price |
| Laser altimeter | LightWare GRF-500 | 10.7 g without cables | $343 to 399 | Preliminary datasheet; listing for the price |
| RTK receiver, for truth only | ArduSimple simpleRTK2B Micro (u-blox ZED-F9P) | not found | Rs 29,412, 12 in stock at DigiKey India | Listing |
| **Three navigation sensors** | | **39.6 g** | **about $6,400 to 7,600** | |

Freight, customs duty, GST, the RTK antenna and cables are not included. With 150 g allowed for mount and cables, the set is near 190 g of the 500 g.

## Camera: the lens decides it

The matcher needs 512 m of ground across the short side of the picture.

| Boson+ | View | Height needed for 512 m | Verdict |
|---|---|---|---|
| 640, 95 degree lens | 95 x 77 degrees | 322 m | **Only one that fits 350 to 480 m** |
| 640, 50 degree lens | 49.9 x 39.3 degrees | 717 m | Too high |
| 320, 92 degree lens | 91.9 x 74.0 degrees | 340 m | Fits, but half the pixels: about 2.5 m each from 480 m |

What the datasheet (release 117, September 2026) adds:

- Gives raw 16-bit pictures at 60 down to 8.6 and 4.3 a second, set by software. Each can carry a frame counter and a time stamp in ms.
- **It can put out a pulse for each picture.** It should lead, not follow: as a follower its picture is only as good near 60 Hz.
- **The lens bends the picture strongly: distortion up to 56 %.** `lens.py` finds the bend from the bench recording and makes the pictures
  straight ([bench.md](bench.md)). Tried on made-up pictures only.
- **Fly at 370 m or more.** 322 m uses the whole 77 degrees, with nothing to spare if the lens sits slightly off centre. A 70 degree square is safe,
  and sees 512 m from 366 m up.
- Buy the shuttered version: the shutter gives the most even picture.
- **The camera falls under US export control (6A003.b.4).** Allow for a licence and an end-user statement. This is probably the longest wait.

Teledyne FLIR lists Tesscorn Systems, Bengaluru, as a distributor. Indian makers (Tonbo Imaging, HFCL) sell thermal cores too; no published
resolution, raw output or lens was found, so ask them as a second source.

## Motion sensor

| | MTi-630 | VectorNav VN-100 | MTi-3 |
|---|---|---|---|
| Roll and pitch | **0.2 degrees** | 0.5 still, 1.0 moving | 0.5 degrees |
| Gyro drift, in run | 8 degrees/h | 5 typical, under 10 | 10 degrees/h |
| Accelerometer drift, in run | 0.010 to 0.015 mg | under 0.04 mg | 0.03 mg |
| Barometer | Yes | Yes | No |
| Sync | Two inputs, one output; time-stamps a pulse | One input, one output | Yes, details not read |
| Weight | 8.9 g | 3.5 g, or 15 g in a case | 0.6 g |

The accuracies are the makers' own, under their own conditions. **The start-up accelerometer bias, which matters most to us, was found for none of
them: ask.** The MTi-630 wins on its two pulse inputs: the camera's pulse goes to one and the RTK's one-second pulse to the
other, so all three share the motion sensor's clock. Voltage levels differ (the camera's pulse is 1.8 V), so a small converter board is needed.

## Altimeter: good enough on paper, with little margin

GRF-500: 500 m on a target reflecting 40 %, in clear air, at 5 readings a second. Accuracy 0.5 m (1 sigma), steps of 0.1 m, up to 10 readings a second.

- At 480 m, 0.5 m is 0.1 % of scale, or 0.3 m at the picture's edge. That is enough.
- Darker or wet ground returns less, so **480 m is not assured**. Test it early, or fly at 370 to 400 m.
- It has no clock or pulse. Its delay must be measured, and that is hard: see [bench.md](bench.md).
- Lumispot DLRF-C1.2-F (1.2 km, 11 g, 0.5 m, listing only) is the one to ask about if 500 m proves too short.

## RTK: hire one for the map check, buy one for the drone

- **Map check on foot:** hire a survey-grade rover with its pole and its correction service.
- **Drone and bench:** the small ZED-F9P board, up to 10 positions a second. Confirm GGA output and the one-second pulse before ordering.
- **Corrections:** Survey of India's network is open to private users at Rs 5,000 a month plus GST for unlimited RTK, stated accuracy 3 cm (search
  summary of its portal; the page itself could not be read). Whether it covers the three sites is **not confirmed**, and one seller says stations are
  sparse in some dry regions.
- **Ask which reference frame and date the corrections use.** India moves about 5 cm a year, so two frames 20 years apart differ by about 1 m, a third
  of the 3 m map mark.

## Order to buy in

1. Now: ask for the camera quotation and its export paperwork, because it takes longest.
2. After the map check: motion sensor, altimeter and RTK board. If the map proves unusable, nothing has been wasted.
3. Do not pay for the camera until the map check is done, unless the seller's wait makes that impossible.

## Questions for the sellers

| To | Ask |
|---|---|
| Camera | Price and delivery to India of 22640AS95 with shutter; frame-rate version; export licence, documents and usual wait; whether the pulse pin is reachable on the USB adapter |
| Motion sensor | Accelerometer bias at start-up and after a year; delivery |
| Altimeter | Range on dry sand, crops and wet soil at night; delay from measurement to output; whether one stands ready to lend |
| RTK hire | Price per day; correction service, its coverage at the three sites, its frame and date; fixed positions as a file |

## Sources

- Boson+ datasheet, release 117: <https://www.acalbfi.com/nl/file/16133/Boson-Plus-Product-Datasheet-Rev-114.pdf>; prices: <https://www.oemcameras.com/products/22640as95>; dealers: <https://oem.flir.com/contact/find-a-dealer/>
- MTi-630: <https://www.xsens.com/hubfs/MTi%20product%20leaflet_07022025_MTi-630.pdf>, <https://www.xsens.com/hubfs/Downloads/Leaflets/MTi%20600-series%20Datasheet.pdf>; prices: <https://www.digikey.com/en/products/detail/xsens-a-movella-brand/MTI-630/10294555>
- MTi-3: <https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/3707/MTi-3.pdf>. VN-100: <https://www.vectornav.com/products/detail/vn-100>
- GRF-500: <https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/7153/LightWareGRF500PreliminarySpecifications.pdf>
- Lumispot: <https://rcdrone.top/products/lumispot-905nm-1-2km-high-re-frequency-lightweight-micro-laser-rangefinder-module>
- RTK board: <https://www.digikey.in/en/products/detail/ardusimple/AS-RTK2B-MICRO-F9P-L1L2UFLTH-00/21525690>
- Survey of India corrections: <https://cors.surveyofindia.gov.in/subscription-charges.html>; coverage remark: <https://www.apeksgnss.com/blog/gnss-surveying-india-cors-rtk-guide/>
