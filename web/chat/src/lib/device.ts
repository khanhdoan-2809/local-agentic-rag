/** A phone or a tablet: focusing a field opens a keyboard over half the page. */
export const typesOnScreen = () => matchMedia("(pointer: coarse)").matches;
