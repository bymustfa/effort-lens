import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { api, unwrap, type Schemas } from "@/api/client";
import { useMe } from "@/auth";
import { DataTable } from "@/components/DataTable";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading } from "@/components/States";
import { formatDateTime } from "@/lib/format";
import { ROLES, rank } from "@/lib/roles";

type UserRow = Schemas["UserRow"];

export default function Page() {
  const { t } = useTranslation("users");
  const { t: tc } = useTranslation();
  const client = useQueryClient();
  const me = useMe();
  const [notice, setNotice] = useState(false);

  const users = useQuery({
    queryKey: ["users"],
    queryFn: () => unwrap(api.GET("/api/v1/users")),
  });
  const change = useMutation({
    mutationFn: ({ id, role }: { id: number; role: string }) =>
      unwrap(api.PATCH("/api/v1/users/{user_id}", { params: { path: { user_id: id } }, body: { role } })),
    onSuccess: () => {
      setNotice(true);
      void client.invalidateQueries({ queryKey: ["users"] });
    },
    onError: () => setNotice(false),
  });

  const myRank = rank(me.data?.user.role ?? "");
  const myId = me.data?.user.id;

  const columns: ColumnDef<UserRow>[] = [
    {
      header: t("cols.name"),
      accessorKey: "name",
      cell: ({ row }) => (
        <>
          {row.original.name}
          {row.original.id === myId ? <span className="ml-2 text-xs text-muted">({t("you")})</span> : null}
        </>
      ),
    },
    { header: t("cols.slack"), accessorKey: "slack_user_id" },
    {
      header: t("cols.role"),
      accessorKey: "role",
      enableSorting: false,
      cell: ({ row }) => {
        const user = row.original;
        const locked = user.id === myId || rank(user.role) > myRank;
        return (
          <select
            className="input"
            aria-label={t("roleFor", { name: user.name })}
            value={user.role}
            disabled={locked || change.isPending}
            onChange={(event) => change.mutate({ id: user.id, role: event.target.value })}
          >
            {ROLES.map((role) => (
              <option key={role} value={role} disabled={rank(role) > myRank}>
                {tc(`roles.${role}`)}
              </option>
            ))}
          </select>
        );
      },
    },
    {
      header: t("cols.lastLogin"),
      accessorKey: "last_login_at",
      cell: ({ row }) =>
        row.original.last_login_at ? formatDateTime(row.original.last_login_at) : t("never"),
    },
  ];

  return (
    <>
      <PageHeader title={tc("nav.users")} subtitle={t("subtitle")} />
      {notice && !change.isError ? (
        <p role="status" className="mb-3 text-sm text-success">
          {t("saved")}
        </p>
      ) : null}
      {change.isError ? (
        <div className="mb-3">
          <ErrorState error={change.error} />
        </div>
      ) : null}
      {users.isPending ? (
        <Loading />
      ) : users.isError ? (
        <ErrorState error={users.error} onRetry={() => void users.refetch()} />
      ) : (
        <DataTable data={users.data} columns={columns} empty={t("empty")} />
      )}
    </>
  );
}
