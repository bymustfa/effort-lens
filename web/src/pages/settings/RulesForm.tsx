import { useTranslation } from "react-i18next";

import type { Schemas } from "@/api/client";

import { Field, NumberField } from "./fields";

export type Weights = Schemas["Weights"];
export type Escalation = Schemas["Escalation"];
export type Draft = { weights: Weights; escalation: Escalation };

const IMPACTS = ["none", "degraded", "blocked"] as const;
const CATEGORIES = ["billing", "hardware", "onboarding", "software", "other"] as const;

const WEIGHT_FIELDS = [
  "customer_messages_min",
  "customer_messages",
  "transfer_each",
  "transfer_max",
  "repeat_topic_30d",
  "reopen",
  "channel_switch",
  "wait_hours_min",
  "wait",
  "frustration_each",
  "repeating_info",
] as const satisfies readonly (keyof Weights)[];

const ESCALATION_FIELDS = [
  "threshold",
  "cooldown_hours",
  "rescore_delta",
  "min_confidence",
] as const satisfies readonly (keyof Escalation)[];

/** The editable weights and escalation rules. Controlled: the page owns the draft. */
export function RulesForm({ draft, onChange }: { draft: Draft; onChange: (draft: Draft) => void }) {
  const { t } = useTranslation("settings");
  const { weights, escalation } = draft;

  const setWeights = (patch: Partial<Weights>) =>
    onChange({ ...draft, weights: { ...weights, ...patch } });
  const setEscalation = (patch: Partial<Escalation>) =>
    onChange({ ...draft, escalation: { ...escalation, ...patch } });

  const routes = Object.entries(escalation.routes ?? {});
  const setRoutes = (next: [string, string][]) =>
    setEscalation({ routes: Object.fromEntries(next) });
  const always = escalation.always_notify ?? [];

  return (
    <div className="flex flex-col gap-6">
      <section className="card p-4" aria-labelledby="weights-title">
        <h2 id="weights-title" className="text-base font-semibold">
          {t("weights.title")}
        </h2>
        <p className="mt-1 text-sm text-muted">{t("weights.help")}</p>
        <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {WEIGHT_FIELDS.map((key) => (
            <Field key={key} label={t(`weights.fields.${key}.label`)} help={t(`weights.fields.${key}.help`)}>
              {(id) => (
                <NumberField id={id} value={weights[key]} onChange={(v) => setWeights({ [key]: v })} />
              )}
            </Field>
          ))}
        </div>
        <h3 className="mt-5 text-sm font-semibold">{t("weights.impact")}</h3>
        <div className="mt-2 grid gap-4 sm:grid-cols-3">
          {IMPACTS.map((impact) => (
            <Field key={impact} label={t(`impact.${impact}`)}>
              {(id) => (
                <NumberField
                  id={id}
                  value={weights.impact?.[impact] ?? 0}
                  onChange={(v) => setWeights({ impact: { ...weights.impact, [impact]: v } })}
                />
              )}
            </Field>
          ))}
        </div>
      </section>

      <section className="card p-4" aria-labelledby="escalation-title">
        <h2 id="escalation-title" className="text-base font-semibold">
          {t("escalation.title")}
        </h2>
        <p className="mt-1 text-sm text-muted">{t("escalation.help")}</p>
        <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {ESCALATION_FIELDS.map((key) => (
            <Field
              key={key}
              label={t(`escalation.fields.${key}.label`)}
              help={t(`escalation.fields.${key}.help`)}
            >
              {(id) => (
                <NumberField
                  id={id}
                  value={escalation[key]}
                  onChange={(v) => setEscalation({ [key]: v })}
                />
              )}
            </Field>
          ))}
          <Field
            label={t("escalation.fields.default_channel.label")}
            help={t("escalation.fields.default_channel.help")}
          >
            {(id) => (
              <input
                id={id}
                className="input w-full"
                value={escalation.default_channel}
                onChange={(event) => setEscalation({ default_channel: event.target.value })}
              />
            )}
          </Field>
        </div>

        <h3 className="mt-5 text-sm font-semibold">{t("routes.title")}</h3>
        <p className="text-xs text-muted">{t("routes.help")}</p>
        <datalist id="settings-categories">
          {CATEGORIES.map((category) => (
            <option key={category} value={category} />
          ))}
        </datalist>
        <ul className="mt-2 flex flex-col gap-2">
          {routes.map(([category, channel], index) => (
            <li key={index} className="flex flex-wrap items-center gap-2">
              <input
                aria-label={t("routes.category")}
                className="input w-40"
                list="settings-categories"
                value={category}
                onChange={(event) => {
                  const next = [...routes];
                  next[index] = [event.target.value, channel];
                  setRoutes(next);
                }}
              />
              <span aria-hidden="true">→</span>
              <input
                aria-label={t("routes.channel")}
                className="input w-48"
                value={channel}
                onChange={(event) => {
                  const next = [...routes];
                  next[index] = [category, event.target.value];
                  setRoutes(next);
                }}
              />
              <button
                type="button"
                className="btn"
                onClick={() => setRoutes(routes.filter((_, i) => i !== index))}
              >
                {t("remove")}
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="btn mt-2"
          onClick={() => setRoutes([...routes, ["", escalation.default_channel]])}
        >
          {t("routes.add")}
        </button>

        <h3 className="mt-5 text-sm font-semibold">{t("always.title")}</h3>
        <p className="text-xs text-muted">{t("always.help")}</p>
        <ul className="mt-2 flex flex-col gap-2">
          {always.map((rule, index) => (
            <li key={index} className="flex flex-wrap items-center gap-2">
              <select
                aria-label={t("always.impact")}
                className="input w-40"
                value={rule.business_impact}
                onChange={(event) =>
                  setEscalation({
                    always_notify: always.map((r, i) =>
                      i === index
                        ? { ...r, business_impact: event.target.value as typeof rule.business_impact }
                        : r,
                    ),
                  })
                }
              >
                {IMPACTS.map((impact) => (
                  <option key={impact} value={impact}>
                    {t(`impact.${impact}`)}
                  </option>
                ))}
              </select>
              <span aria-hidden="true">→</span>
              <input
                aria-label={t("routes.channel")}
                className="input w-48"
                value={rule.channel}
                onChange={(event) =>
                  setEscalation({
                    always_notify: always.map((r, i) =>
                      i === index ? { ...r, channel: event.target.value } : r,
                    ),
                  })
                }
              />
              <button
                type="button"
                className="btn"
                onClick={() => setEscalation({ always_notify: always.filter((_, i) => i !== index) })}
              >
                {t("remove")}
              </button>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="btn mt-2"
          onClick={() =>
            setEscalation({
              always_notify: [
                ...always,
                { business_impact: "blocked", channel: escalation.default_channel },
              ],
            })
          }
        >
          {t("always.add")}
        </button>
      </section>
    </div>
  );
}
