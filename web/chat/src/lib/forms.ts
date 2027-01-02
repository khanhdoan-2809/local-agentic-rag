import { z } from "@shared/lib/zod";

export const PASSWORD_RULE = "Từ 15 đến 128 ký tự, không chứa email của bạn.";

export const email = z.string().trim().min(1, "Hãy nhập email.");
export const password = z.string().min(1, "Hãy nhập mật khẩu.");
export const newPassword = z
  .string()
  .min(15, "Mật khẩu cần ít nhất 15 ký tự.")
  .max(128, "Mật khẩu có nhiều nhất 128 ký tự.");
