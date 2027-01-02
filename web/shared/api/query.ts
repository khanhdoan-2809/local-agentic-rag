import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "./client";

export const newQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        // Asking again helps when the server had a problem, not when it refused.
        retry: (failures, error) =>
          failures < 2 && !(error instanceof ApiError && error.status < 500),
      },
    },
  });
