import { z } from "zod";

// Zod otherwise tries to compile code, which the Content-Security-Policy forbids.
z.config({ jitless: true });

export { z };
