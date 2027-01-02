import { useSyncExternalStore } from "react";

import { closeNotice, notice, onNotice } from "@/lib/notices";
import { Button } from "@shared/components/ui/button";
import { Icon } from "@shared/components/ui/icons";

/** Always in the page: screen readers only read out changes in a region they know. */
export function Notice() {
  const text = useSyncExternalStore(onNotice, notice);

  return (
    <div role="status" className="fixed right-4 bottom-4 z-20 max-w-[calc(100vw-2rem)]">
      {text && (
        <div className="bg-card flex items-center gap-2 rounded-lg border py-1.5 pr-1.5 pl-4 shadow-lg">
          <Icon name="check" className="text-success" />
          {text}
          <Button variant="ghost" size="icon" aria-label="Close" onClick={closeNotice}>
            <Icon name="close" />
          </Button>
        </div>
      )}
    </div>
  );
}
