// Whether what this build reads is the mocks' sample.
//
// The maquette draws a few sentences and figures about its OWN data: that the
// list ends where the sample does, that a search ran twelve minutes ago. They
// are true of the mocks' answers alone, and said over a server's they are
// false. The app build holds no mock layer, and the design host sends every
// operation v1 serves to v1 — so neither of them reads the sample.

/**
 * Whether the reads of this build are answered by the mocks' sample.
 *
 * @param mocksBuiltIn Whether the build holds the mock layer.
 * @param designHost Whether this is the design host's build.
 * @returns True on the maquette alone.
 */
export function readsTheMocksSample(
  mocksBuiltIn: boolean = __MOCKS_BUILT_IN__,
  designHost: boolean = __DESIGN_HOST__,
): boolean {
  return mocksBuiltIn && !designHost;
}
