import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { TriangleAlert } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError, errorMessage } from "@/core/api/client";
import type { ConnectionProfile, ConnectorType, JsonSchemaProp } from "@/core/api/types";
import { Button } from "@/core/ui/button";
import { Dialog } from "@/core/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "@/core/ui/field";
import { announce } from "@/core/ui/live-region";
import { connectionsKey } from "./api";

type Config = Record<string, unknown>;

function defaults(type: ConnectorType | undefined): Config {
  const props = type?.config_schema.properties ?? {};
  return Object.fromEntries(Object.entries(props).map(([k, p]) => [k, p.default ?? (p.type === "boolean" ? false : "")]));
}

/** Client-side mirror of the JSON-schema rules; the API stays the authority. */
function configError(prop: JsonSchemaProp, label: string, value: unknown, required: boolean): string | undefined {
  if (prop.type === "boolean" || prop.enum) return undefined;
  const text = String(value ?? "");
  if (!text.trim()) return required ? `Nhập ${label}.` : undefined;
  if (prop.type === "integer" || prop.type === "number") {
    const n = Number(text);
    if (prop.type === "integer" && !Number.isInteger(n)) return "Nhập số nguyên.";
    if (prop.minimum !== undefined && n < prop.minimum) return `Giá trị nhỏ nhất là ${prop.minimum}.`;
    if (prop.maximum !== undefined && n > prop.maximum) return `Giá trị lớn nhất là ${prop.maximum}.`;
    return undefined;
  }
  if (prop.minLength !== undefined && text.length < prop.minLength) return `Nhập ít nhất ${prop.minLength} ký tự.`;
  if (prop.maxLength !== undefined && text.length > prop.maxLength) return `Nhập tối đa ${prop.maxLength} ký tự.`;
  if (prop.pattern && !new RegExp(prop.pattern).test(text)) return `${label} không đúng định dạng.`;
  return undefined;
}

function urlProblem(url: string, schemes: string[]): string | undefined {
  if (!url) return "Nhập địa chỉ máy chủ.";
  const m = /^([a-z][a-z0-9+.-]*):\/\/([^\s/?#]+)\S*$/i.exec(url);
  if (!m || !schemes.includes(m[1]!.toLowerCase())) return `Địa chỉ phải bắt đầu bằng ${schemes.map((s) => `${s}://`).join(" hoặc ")}`;
  if (m[2]!.includes("@")) return "Không ghi tên đăng nhập hoặc mật khẩu trong địa chỉ.";
  return undefined;
}

/** Renders a connector's non-secret config from its JSON schema (string, number, boolean, enum). */
function ConfigField({
  name,
  prop,
  value,
  required,
  error,
  showError,
  onChange,
}: {
  name: string;
  prop: JsonSchemaProp;
  value: unknown;
  required: boolean;
  error?: string;
  showError: boolean;
  onChange: (v: unknown) => void;
}) {
  const label = prop.title ?? name;
  if (prop.type === "boolean")
    return <Switch label={label} description={prop.description} checked={Boolean(value)} onChange={onChange} />;
  const numeric = prop.type === "integer" || prop.type === "number";
  const control = prop.enum ? (
    <Select value={String(value ?? "")} onChange={(e) => onChange(e.target.value)}>
      {prop.enum.map((o) => (
        <option key={o} value={o}>
          {ENUM_LABEL[o] ?? o}
        </option>
      ))}
    </Select>
  ) : prop.multiline ? (
    <Textarea value={String(value ?? "")} onChange={(e) => onChange(e.target.value)} rows={6} spellCheck={false} className="font-mono text-sm" />
  ) : (
    <Input
      type={numeric ? "number" : "text"}
      value={String(value ?? "")}
      onChange={(e) => onChange(numeric && e.target.value !== "" ? Number(e.target.value) : e.target.value)}
    />
  );
  return (
    <Field label={label} hint={prop.description} required={required} error={error} showError={showError}>
      {control}
    </Field>
  );
}

const ENUM_LABEL: Record<string, string> = {
  onprem: "On-prem (authtoken)",
  cloud: "Cloud (Zoho OAuth)",
  ntlm: "NTLM (khuyến nghị)",
  basic: "Basic",
};

export function ConnectionFormDialog({
  open,
  onClose,
  types,
  profile,
}: {
  open: boolean;
  onClose: () => void;
  types: ConnectorType[];
  profile?: ConnectionProfile;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const editing = Boolean(profile);
  const [systemType, setSystemType] = useState("");
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [environment, setEnvironment] = useState<"prod" | "test">("prod");
  const [enabled, setEnabled] = useState(true);
  const [config, setConfig] = useState<Config>({});
  const [notes, setNotes] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [serverError, setServerError] = useState("");
  /** API validation messages keyed "base_url" or "config.<field>", dropped when that field is edited. */
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const forget = (key: string) => setFieldErrors(({ [key]: _, ...rest }) => rest);

  useEffect(() => {
    if (!open) return;
    const t = profile?.system_type ?? types[0]?.system_type ?? "";
    setSystemType(t);
    setName(profile?.name ?? "");
    setBaseUrl(profile?.base_url ?? "");
    setEnvironment(profile?.environment ?? "prod");
    setEnabled(profile?.enabled ?? true);
    setConfig(profile ? { ...defaults(types.find((x) => x.system_type === t)), ...profile.config } : defaults(types.find((x) => x.system_type === t)));
    setNotes(profile?.notes ?? "");
    setSubmitted(false);
    setServerError("");
    setFieldErrors({});
  }, [open, profile, types]);

  const type = types.find((t) => t.system_type === systemType);
  const props = type?.config_schema.properties ?? {};
  const visible = Object.entries(props).filter(([, prop]) => Object.entries(prop["x-show-when"] ?? {}).every(([k, v]) => config[k] === v));
  const required = type?.config_schema.required ?? [];
  const configErrors = Object.fromEntries(
    visible.map(([k, prop]) => [k, configError(prop, prop.title ?? k, config[k], required.includes(k))]),
  );
  const url = type?.fixed_base_url || baseUrl.trim();
  const urlError = urlProblem(url, type?.url_schemes ?? ["https", "http"]);
  const caChanged =
    Boolean(profile?.credentials.read || profile?.credentials.write) &&
    String(config.ca_bundle_pem ?? "").trim() !== String(profile?.config.ca_bundle_pem ?? "").trim();
  const nameError = !name.trim() ? "Đặt tên cho kết nối." : undefined;

  const save = useMutation({
    mutationFn: () => {
      // Only keys the connector still declares (old profiles keep removed ones); an empty number means "use the default".
      const sent = Object.fromEntries(
        Object.entries(config).filter(([k, v]) => k in props && !(v === "" && ["integer", "number"].includes(props[k]!.type ?? ""))),
      );
      const body = { name: name.trim(), base_url: url, environment, enabled, config: sent, notes };
      return profile
        ? api<ConnectionProfile>(`/api/core/connections/${profile.id}`, { method: "PATCH", json: { ...body, version: profile.version } })
        : api<ConnectionProfile>("/api/core/connections", { method: "POST", json: { ...body, system_type: systemType } });
    },
    onSuccess: async (saved) => {
      await qc.invalidateQueries({ queryKey: connectionsKey });
      if (saved.credentials_cleared)
        toast.warning("Đã lưu. Địa chỉ hoặc CA/TLS đã đổi nên credential cũ, kể cả khoá API cá nhân, đã bị xoá. Hãy nhập lại credential.");
      else toast.success(editing ? "Đã lưu thay đổi kết nối." : "Đã thêm kết nối. Nhập credential Read để bắt đầu sử dụng.");
      onClose();
      // Step 2: the detail page opens the Read credential dialog straight away.
      if (!editing) navigate(`/settings/connections/${saved.id}?credential=read`);
    },
    onError: (e) => {
      const msg = errorMessage(e);
      const details = e instanceof ApiError && Array.isArray(e.details) ? (e.details as { loc: string[]; msg: string }[]) : [];
      const matched: Record<string, string> = {};
      const rest: string[] = [];
      for (const d of details) {
        const key = d.loc.join(".");
        if (key === "base_url" || visible.some(([k]) => key === `config.${k}`)) matched[key] = d.msg;
        else rest.push(d.msg);
      }
      setFieldErrors(matched);
      // Everything landed on a field: no banner needed.
      setServerError(Object.keys(matched).length && !rest.length ? "" : [msg, ...rest].join(" "));
      announce([msg, ...Object.values(matched), ...rest].join(" "));
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    setFieldErrors({});
    setServerError("");
    if (urlError || nameError || Object.values(configErrors).some(Boolean)) {
      announce("Vui lòng sửa các trường được đánh dấu.");
      return;
    }
    save.mutate();
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={editing ? `Sửa kết nối ${profile?.name}` : "Thêm kết nối hệ thống"}
      description={editing ? undefined : "Bước 1/2: thông tin máy chủ. Bấm “Tiếp: nhập credential” để sang bước nhập credential (luôn được mã hoá)."}
      size="md"
    >
      <form onSubmit={submit} noValidate className="space-y-4">
        <Field label="Loại hệ thống" required hint={type?.description}>
          <Select
            value={systemType}
            disabled={editing}
            onChange={(e) => {
              setSystemType(e.target.value);
              setConfig(defaults(types.find((t) => t.system_type === e.target.value)));
              setSubmitted(false);
              setFieldErrors({});
              setServerError("");
            }}
          >
            {types.map((t) => (
              <option key={t.system_type} value={t.system_type}>
                {t.display_name}
              </option>
            ))}
          </Select>
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Tên kết nối" required error={nameError} showError={submitted}>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={type ? `${type.display_name} – Prod` : ""} />
          </Field>
          <Field label="Môi trường">
            <Select value={environment} onChange={(e) => setEnvironment(e.target.value as "prod" | "test")}>
              <option value="prod">Production</option>
              <option value="test">Test</option>
            </Select>
          </Field>
        </div>
        <Field
          label="Địa chỉ máy chủ (Base URL)"
          required
          error={fieldErrors.base_url ?? urlError}
          showError={submitted || Boolean(fieldErrors.base_url)}
          hint={type?.fixed_base_url ? "Địa chỉ cố định của Microsoft, không sửa được." : type?.base_url_hint && `Ví dụ: ${type.base_url_hint}`}
        >
          <Input
            value={type?.fixed_base_url || baseUrl}
            readOnly={Boolean(type?.fixed_base_url)}
            onChange={(e) => {
              setBaseUrl(e.target.value);
              forget("base_url");
            }}
            inputMode="url"
            spellCheck={false}
            className="font-mono"
          />
        </Field>
        {type && Object.keys(props).length > 0 && (
          <fieldset className="space-y-3 rounded-sm border border-line p-3">
            <legend className="px-1 text-sm font-semibold">Cấu hình {type.display_name}</legend>
            {visible.map(([key, prop]) => (
              <div key={key} className="space-y-1">
                <ConfigField
                  name={key}
                  prop={prop}
                  value={config[key]}
                  required={required.includes(key)}
                  error={fieldErrors[`config.${key}`] ?? configErrors[key]}
                  showError={submitted || Boolean(fieldErrors[`config.${key}`])}
                  onChange={(v) => {
                    setConfig((c) => ({ ...c, [key]: v }));
                    forget(`config.${key}`);
                  }}
                />
                {key === "ca_bundle_pem" && caChanged && (
                  <p className="flex items-start gap-1.5 rounded-sm bg-waiting-soft px-2.5 py-2 text-sm text-waiting">
                    <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    Đổi CA sẽ xoá credential đã lưu; bạn cần nhập lại.
                  </p>
                )}
              </div>
            ))}
          </fieldset>
        )}
        <Switch label="Bật kết nối" description="Khi tắt, các module không dùng kết nối này." checked={enabled} onChange={setEnabled} />
        <Field label="Ghi chú">
          <Textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
        </Field>
        {serverError && (
          <p role="alert" className="rounded-sm bg-failed-soft px-2.5 py-2 text-sm text-failed">
            {serverError}
          </p>
        )}
        <div className="flex justify-end gap-2 border-t border-line pt-3">
          <Button onClick={onClose}>Huỷ</Button>
          <Button type="submit" variant="primary" loading={save.isPending}>
            {editing ? "Lưu thay đổi" : "Tiếp: nhập credential"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
