import { useQuery } from "@tanstack/react-query";

import { api, read } from "./client";

export const useMe = () =>
  useQuery({ queryKey: ["me"], queryFn: () => read(api.GET("/api/v1/users/me")) });

export const useStatus = () =>
  useQuery({ queryKey: ["status"], queryFn: () => read(api.GET("/api/v1/status")) });
