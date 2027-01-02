import { createApi } from "@shared/api/client";

import type { components, paths } from "./schema";

export { ApiError, done, read } from "@shared/api/client";

export type Schemas = components["schemas"];

export const api = createApi<paths>();
