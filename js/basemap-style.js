/**
 * "Quiet streets": the colours the iOS app's offline London map is drawn in.
 *
 * protomaps-leaflet turns a flavour (a flat table of colours) into its paint
 * and label rules at run time (`protomapsL.paintRules(flavour)`,
 * `protomapsL.labelRules(flavour, 'en')`), so the map file itself is never
 * changed: this only restyles it on the device.
 *
 * Start point: the `light` flavour of @protomaps/basemaps 5.x as bundled in
 * vendor/protomaps-leaflet (visual design © Protomaps LLC, released under
 * CC0 1.0). Changes, so that plaques stay the strongest thing on the map:
 *   - water a pale, still clearly blue tone (light's #80deea cyan competed
 *     with the markers; grayscale made the Thames grey);
 *   - parks, woods and grass soft greens;
 *   - land, buildings and casings warm light greys close to the app's
 *     #E8EAE6 map background;
 *   - street, district and place labels darker, for legibility outdoors;
 *   - points-of-interest label colours muted.
 * Every key of the flavour is listed because the renderer reads them all.
 */
export const QUIET_STREETS = Object.freeze({
  background: '#e4e6e1',
  earth: '#eeece6',
  park_a: '#d9e8d0',
  park_b: '#c3e0b5',
  hospital: '#efe5e3',
  industrial: '#e6e6e2',
  school: '#efe8de',
  wood_a: '#d6e6cd',
  wood_b: '#bcdcae',
  pedestrian: '#f3f1ec',
  scrub_a: '#dae7d2',
  scrub_b: '#c8e0bc',
  glacier: '#f2f2f2',
  sand: '#ece8dc',
  beach: '#efe9d6',
  aerodrome: '#e5e6e9',
  runway: '#f4f4f6',
  water: '#a7c8e4',
  zoo: '#d9e8d0',
  military: '#e6e6e2',
  tunnel_other_casing: '#e4e1db',
  tunnel_minor_casing: '#e4e1db',
  tunnel_link_casing: '#e4e1db',
  tunnel_major_casing: '#e4e1db',
  tunnel_highway_casing: '#e4e1db',
  tunnel_other: '#ebe9e4',
  tunnel_minor: '#ebe9e4',
  tunnel_link: '#ebe9e4',
  tunnel_major: '#ebe9e4',
  tunnel_highway: '#ebe9e4',
  pier: '#e2dfd8',
  buildings: '#e0dcd4',
  minor_service_casing: '#dedad2',
  minor_casing: '#d9d5cc',
  link_casing: '#d6d1c7',
  major_casing_late: '#d2cdc2',
  highway_casing_late: '#cec8bc',
  other: '#f7f6f2',
  minor_service: '#fbfaf7',
  minor_a: '#ffffff',
  minor_b: '#ffffff',
  link: '#ffffff',
  major_casing_early: '#d2cdc2',
  major: '#ffffff',
  highway_casing_early: '#cec8bc',
  highway: '#fffdf6',
  railway: '#b6bcc1',
  boundaries: '#b3b3b3',
  bridges_other_casing: '#dedad2',
  bridges_minor_casing: '#d9d5cc',
  bridges_link_casing: '#d6d1c7',
  bridges_major_casing: '#d2cdc2',
  bridges_highway_casing: '#cec8bc',
  bridges_other: '#f7f6f2',
  bridges_minor: '#ffffff',
  bridges_link: '#ffffff',
  bridges_major: '#ffffff',
  bridges_highway: '#fffdf6',
  roads_label_minor: '#55504f',
  roads_label_minor_halo: '#ffffff',
  roads_label_major: '#4a4544',
  roads_label_major_halo: '#ffffff',
  ocean_label: '#4f739c',
  subplace_label: '#5f5f5f',
  subplace_label_halo: '#f4f3ee',
  city_label: '#3c3c3c',
  city_label_halo: '#f4f3ee',
  state_label: '#9a9a9a',
  state_label_halo: '#f4f3ee',
  country_label: '#8a8a8a',
  address_label: '#7a7474',
  address_label_halo: '#ffffff',
  pois: {
    blue: '#557797', green: '#4d7a5b', lapis: '#5a6c98', pink: '#8a6a80',
    red: '#8c6464', slategray: '#68677a', tangerine: '#86684a', turquoise: '#4d8389',
  },
  landcover: {
    grassland: 'rgba(222, 236, 214, 1)', barren: 'rgba(243, 238, 225, 1)',
    urban_area: 'rgba(232, 231, 226, 1)', farmland: 'rgba(226, 236, 218, 1)',
    glacier: 'rgba(255, 255, 255, 1)', scrub: 'rgba(232, 236, 218, 1)',
    forest: 'rgba(209, 228, 205, 1)',
  },
});
