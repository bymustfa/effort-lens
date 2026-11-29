import { useTranslation } from "react-i18next";

import type { Schemas } from "@/api/client";
import { formatNumber } from "@/lib/format";

/** The score's parts as the server computed them. The UI only lays them out. */
export function Breakdown({
  items,
  uncapped,
  ces,
}: {
  items: Schemas["BreakdownItem"][];
  uncapped: number | null | undefined;
  ces: number | null | undefined;
}) {
  const { t } = useTranslation("decisions");
  const capped = uncapped !== null && uncapped !== undefined && ces !== null && ces !== undefined && uncapped > ces;

  return (
    <table className="w-full text-sm">
      <tbody>
        {items.map((item) => (
          <tr
            key={item.key}
            data-testid="breakdown-row"
            className={`border-b border-border last:border-0 ${item.points === 0 ? "text-muted" : ""}`}
          >
            <th scope="row" className="py-1.5 pr-3 text-left font-normal">
              {item.label}
              {item.points === 0 ? <span className="sr-only"> ({t("breakdown.zero")})</span> : null}
            </th>
            <td className="py-1.5 text-right tabular-nums">
              {item.points > 0 ? "+" : ""}
              {formatNumber(item.points)}
            </td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        {capped ? (
          <tr className="text-muted">
            <th scope="row" className="pt-2 pr-3 text-left font-normal">
              {t("breakdown.total")}
            </th>
            <td className="pt-2 text-right tabular-nums">{formatNumber(uncapped)}</td>
          </tr>
        ) : null}
        <tr className="font-semibold">
          <th scope="row" className="pt-2 pr-3 text-left">
            {t("breakdown.final")}
            {capped ? <span className="ml-2 text-xs font-normal text-muted">{t("breakdown.capped")}</span> : null}
          </th>
          <td className="pt-2 text-right tabular-nums">{formatNumber(ces)}</td>
        </tr>
      </tfoot>
    </table>
  );
}
