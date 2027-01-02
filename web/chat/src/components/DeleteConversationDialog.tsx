import { useMutation, useQueryClient } from "@tanstack/react-query";

import { ErrorMessage } from "@/components/ErrorMessage";
import { deleteConversation } from "@/conversation";
import { Button } from "@shared/components/ui/button";
import { Dialog, DialogFooter } from "@shared/components/ui/dialog";

export function DeleteConversationDialog({
  id,
  question,
  onClose,
}: {
  id: string;
  question: string;
  onClose: () => void;
}) {
  const client = useQueryClient();

  const remove = useMutation({
    mutationFn: () => deleteConversation(id),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["conversations"] });
      onClose();
    },
  });

  return (
    <Dialog title="Xóa cuộc trò chuyện?" onClose={onClose} closable={!remove.isPending}>
      <div className="grid gap-3">
        <p className="wrap-anywhere">
          Mọi câu hỏi và câu trả lời trong <strong>“{question}”</strong> sẽ bị xóa vĩnh viễn.
        </p>
        {remove.error && <ErrorMessage error={remove.error} />}
      </div>
      <DialogFooter>
        <Button variant="outline" disabled={remove.isPending} onClick={onClose}>
          Hủy
        </Button>
        <Button variant="destructive" disabled={remove.isPending} onClick={() => remove.mutate()}>
          Xóa
        </Button>
      </DialogFooter>
    </Dialog>
  );
}
