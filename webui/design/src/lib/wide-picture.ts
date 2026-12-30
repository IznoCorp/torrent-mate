// THE WIDE PICTURES OF THE MEDIA SHEETS, as files: which are here, decoded, and which are still coming.
//
// A sheet opened on a picture that is here draws it from its first frame; one whose picture is coming draws the poster
// and is told when the picture can be laid over it. Read ahead (`app/read-ahead.ts`) and the sheet ask the same table,
// so a file is asked once and a sheet opened meanwhile waits for the read already out.
//
// THE PICTURE IS KEPT, not its address alone: the browser gives an image back within a frame only while something
// holds it. It drops the decoded pixels by itself when it needs the room; what is held is the file.

/** One picture: the image that holds its file, whether it is decoded, and what to wait on until it is. */
type Picture = { image: HTMLImageElement; arrived: boolean; ready: Promise<void> };

/** How many are held: « Suivis » is a few dozens, a file is some 400 KB. */
const HELD_MAX = 60;

const pictures = new Map<string, Picture>();

/**
 * Whether a wide picture can be drawn in the frame that asks.
 *
 * @param address The picture's address.
 * @returns True once its file is here and decoded.
 */
export function wideArrived(address: string): boolean {
  return pictures.get(address)?.arrived === true;
}

/**
 * The image that holds a picture, for the banner to draw: that very one, so that no second read of its file is ever
 * made, whatever the browser keeps of a host that sends no cache policy (TVDB's sends none).
 *
 * @param address The picture's address.
 * @returns The image, or undefined when it is not here.
 */
export function wideImage(address: string): HTMLImageElement | undefined {
  const picture = pictures.get(address);
  return picture?.arrived === true ? picture.image : undefined;
}

/**
 * Loads a wide picture, or joins the load already out.
 *
 * @param address The picture's address.
 * @param ahead Whether nobody waits for it: the browser then loads it after everything else.
 * @returns What settles once it can be drawn; rejected when its file cannot be loaded, which is not remembered.
 */
export function wideArrival(address: string, ahead = false): Promise<void> {
  const known = pictures.get(address);
  if (known !== undefined) return known.ready;
  const image = new Image();
  if (ahead) image.fetchPriority = "low";
  // DECODED WITH THE FRAME THAT DRAWS IT: the default lets the browser paint that frame without it.
  image.decoding = "sync";
  image.alt = "";
  image.src = address;
  const picture: Picture = { image, arrived: false, ready: Promise.resolve() };
  picture.ready = image.decode().then(
    () => { picture.arrived = true; },
    (failure: unknown) => {
      if (pictures.get(address) === picture) pictures.delete(address);
      throw failure;
    },
  );
  pictures.set(address, picture);
  const [oldest] = pictures.keys();
  if (pictures.size > HELD_MAX && oldest !== undefined) pictures.delete(oldest);
  return picture.ready;
}

/**
 * Gives up a wide picture still on its way; one already here is kept.
 *
 * @param address The picture's address.
 */
export function giveUpWide(address: string): void {
  const picture = pictures.get(address);
  if (picture === undefined || picture.arrived) return;
  pictures.delete(address);
  picture.image.src = "";
}
