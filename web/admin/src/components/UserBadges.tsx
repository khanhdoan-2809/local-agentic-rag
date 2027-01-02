import type { Schemas } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { formatDateTime, isFuture } from "@/lib/format";

export function UserBadges({ user }: { user: Schemas["UserSummary"] }) {
  return (
    <span className="flex flex-wrap gap-1.5">
      {user.is_active ? <Badge tone="success">Active</Badge> : <Badge tone="danger">Disabled</Badge>}
      {!user.has_password && <Badge>No password yet</Badge>}
      {isFuture(user.locked_until) && (
        <Badge tone="warning">Chat locked until {formatDateTime(user.locked_until!)}</Badge>
      )}
      {isFuture(user.admin_locked_until) && (
        <Badge tone="warning">Portal locked until {formatDateTime(user.admin_locked_until!)}</Badge>
      )}
    </span>
  );
}
