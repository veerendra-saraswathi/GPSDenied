# Own night data with survey-grade truth: plan

Written 2026-12-26, before any of it is done, so that the pass marks cannot be fitted to the results.
It covers milestone M2 and starts M3 in the [README](../README.md). **Nothing has been bought, booked or permitted.**

## The question

On real night images 95 % of positions were within 7.7 to 15.5 m; 10 m is needed. The public data cannot say
how much of that is the matcher and how much the map, because the two are out of line by up to about 12 m in
places ([results](results.md)). Own data with survey-grade GPS (RTK, good to a few centimetres) can.

## What decides the order

| Fact | Consequence |
|---|---|
| The matcher needs 512 m of ground in view. With its 75 degree lens that means **335 m up or more** | It cannot be tried from low flight as it is |
| Above 120 m (400 ft) is a yellow zone, which needs permission from air traffic control [1] | High flight waits for permission |
| Flight beyond the pilot's sight has no general framework yet; it needs a case-by-case approval [2] | The 10 km flight waits longest |
| No drone is bought before Gate A of the statement of work | Start with work that needs none |

**Changed on 2026-12-30:** the operator reports that permissions are in hand or on the way. High flights then no longer wait, so the
order is now stage 0 and stage 1 side by side, then stage 4, then stage 5. Stages 2 and 3 are kept as the fallback if permission for
high flight is late. The pass marks are unchanged. The matcher may be improved on some of the high flights, but it is judged on
at least 3 others.

As first planned, low flights are used to **build a surveyed thermal picture of the ground**, a kilometre across. The simulator
then flies over it at 380 to 480 m, as it does over the public data now, but with a truth that can be trusted.

## Stages

| Stage | Work | Needs | Pass mark |
|---|---|---|---|
| 0. Map check, on foot | Survey 20 or more clear points at each of 3 sites and compare them with the satellite map | RTK receiver, hired. No drone | Map out by at most 3 m RMS on each axis, or 1.5 m once shifted |
| 1. Bench | Camera, altimeter, motion sensor and RTK on one clock; angle between camera and motion sensor measured | Sensors | Clocks within 5 ms. Angle within 0.1 degree. 500 g or less on the scale |
| 2. Low night flights, 110 m | Cover 1.2 x 1.2 km at 2 or more sites, in sight, by day first, then at night | Green zone, landowner's consent, hired drone and pilot | Stitched picture within 1 m RMS of ground points **not used** to make it |
| 3. Simulated flight over that ground | The trained matcher, then one improved on these pictures, on ground kept aside | Stage 2 | 95 % within 10 m, and the claimed error holds 95 % of the time |
| 4. High night flights, 350 to 480 m | The real thing, recorded, over the same sites | Written permission | The same, on at least 3 flights not used for tuning |
| 5. Long flight | 30 minutes, more than 10 km, live on the Jetson | Approval for flight beyond sight | The specification |

Stage 3 has limits: about 1 km of ground is far smaller than a real flight, so it can show that the method fails, or is
promising. It cannot show that it passes. Only stages 4 and 5 can.

## Where the 10 m may go

95 % within 10 m is about 4.1 m RMS on each axis, if errors are random. The shares below are a budget, not a measurement.

| Source | Share, RMS on each axis | How it is measured |
|---|---|---|
| Map out of line | 3.0 m | Stage 0 |
| Matcher | 2.5 m | Stage 3 |
| Tilt: 0.2 degrees at 480 m is 1.7 m, partly averaged out | 1.0 m | Stages 1 and 4 |
| **Together** | **4.0 m** | |

If stage 0 lets the map be corrected to 1.5 m, the whole comes to 3.1 m, or 95 % within about 7.5 m.

## Stage 0, step by step

1. Choose 3 sites unlike each other, such as farmland, scrub or forest edge, and a village edge. Each at least 1.5 km across, in a
   green zone on the Digital Sky map, so that stage 2 can use them.
2. Pick 25 points a site on the satellite map, spread out: corners of concrete slabs, road markings, wall corners at ground
   level. Not roofs, trees or anything tall: a picture taken at a slant shifts them.
   Where there is little concrete, wall and pond corners come next, then track junctions and field boundaries. Those can be read only to
   about 1 to 2 m. That hardly moves the mean shift of 25 points (0.2 to 0.4 m), but it uses up much of the 1.5 m mark, so a
   narrow miss there is not proof of a bad map: give the result for the sharp points separately.
3. **Write down their map positions and save the file before going.** Reading them afterwards invites wishful picking.
4. Survey each point twice, at least an hour apart. If the two differ by more than 5 cm, survey it a third time.
   Use fixed RTK only. Note the reference frame that the correction service uses.
5. Note every point that could not be found or had changed. Do not replace it with a better one.
6. `python -m gpsdenied.mapcheck points.csv` gives the shift, the spread and the verdict.
7. Do the same for a second map source, picked for a licence that allows use in a product.

**What follows from it.** Good as it is: the matcher is the problem, and stage 3 is where to work. Good once shifted: a
few surveyed points for each operating area become part of the product. Not good enough: find another map before
spending on flights.

## Stage 1

The procedure and the program that judges it are in [bench.md](bench.md), written before any hardware was bought.

## Stage 2, sizes

- 110 m up with a 75 degree lens sees 169 m of ground, at about 0.33 m for each of 512 pixels.
- Tracks 68 m apart overlap by 60 %. A 1.2 km square takes 18 tracks, 21 km: 36 minutes at 10 m/s, before turns.
- Lay out 10 targets that show both by day and in thermal at night, such as foil sheets, and survey them. Use 5 to make the
  picture and 5 only to check it.
- The estimator never sees the RTK positions.
- Fly at two times of night. Ground warms and cools differently, and the matcher has seen only one place.

## Permissions: to be confirmed in writing before any flight

This is a reading of public summaries, not legal advice.

- Research flights need no type certificate, number, prior permission or pilot licence, **if** the operator is of a listed
  kind, such as a startup recognised by DPIIT, a recognised research or teaching institution, or a drone maker with a GST number [1], and
  stays in a green zone, on its own premises or on open ground under its control [3].
- Green zone ends at 120 m, or at 60 m between 8 and 12 km from an airport [1].
- **Night: not settled.** The summaries read do not mention it, and other sources disagree. Ask DGCA.
- Survey data finer than 1 m may be made and kept only by Indian entities, and stored in India, under the 2021
  geospatial guidelines; read in a search summary only. Until checked, **own survey points and pictures stay out of this
  public repository.**

Whatever the rules allow: a safety pilot with a working GPS receiver, no people below, and the software gives a position only.
It never steers.

1. Ministry of Civil Aviation backgrounder on the Drone Rules 2021, 28 January 2022, <https://static.pib.gov.in/WriteReadData/specificdocs/documents/2022/jan/doc202212810701.pdf>
2. DGCA public notice of 4 July 2026, as reported by [Sigma Chambers](https://www.sigmachambers.in/post/drone-law-brief-july-2026-dgca-warns-against-unauthorised-bvlos-operations-fcc-extends-trusted-supply-exceptions); the notice itself was not read
3. Khaitan & Co, 6 September 2021, <https://www.khaitanco.com/sites/default/files/2021-09/Ergo_06092021.pdf>

## Still to decide

- Who operates: which kind of entity, and so whether the research exemption applies.
- The three sites: chosen as a draft on 2026-12-30, not yet checked against the airspace map. Their positions are kept outside this
  repository.
- Hire or buy. This plan hires until Gate A is passed.
