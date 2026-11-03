{{- define "stafett-worker.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "stafett-worker.secretName" -}}
{{- .Values.secret.existingSecret | default (include "stafett-worker.fullname" .) -}}
{{- end -}}

{{/* The role's image; call with (dict "root" $ "role" "enqueue"). */}}
{{- define "stafett-worker.image" -}}
{{ .root.Values.image.repository }}-{{ .role }}:{{ .root.Values.image.tag | default .root.Chart.AppVersion }}
{{- end -}}

{{/* Selector labels; call with (dict "root" $ "component" "enqueue"). */}}
{{- define "stafett-worker.selectorLabels" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "stafett-worker.labels" -}}
{{ include "stafett-worker.selectorLabels" . }}
app.kubernetes.io/version: {{ .root.Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version }}
{{- end -}}

{{- define "stafett-worker.containerSecurityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
{{- end -}}

{{- define "stafett-worker.databaseUrl" -}}
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ include "stafett-worker.secretName" . }}
      key: DATABASE_URL
{{- end -}}

{{/*
The pod spec both roles share, up to the role's own container. Call with
(dict "root" $ "role" "enqueue"). Every pod runs pgqueuer's upgrade into
schema "stafett" (ADR 0004) as an init container, so no pod starts on a schema
older than its image. It is idempotent, and pgqueuer's schema lock serialises
concurrent runs. Not a pre-install hook: hooks run before the chart's own
Secret exists.
*/}}
{{- define "stafett-worker.podSpec" -}}
{{- $root := .root -}}
automountServiceAccountToken: false
# Service links inject <SERVICE>_PORT=tcp://... variables; a Service named
# "stafett" would collide with STAFETT_PORT.
enableServiceLinks: false
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  seccompProfile:
    type: RuntimeDefault
{{- with $root.Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with $root.Values.nodeSelector }}
nodeSelector:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with $root.Values.tolerations }}
tolerations:
  {{- toYaml . | nindent 2 }}
{{- end }}
initContainers:
  - name: setup
    image: {{ include "stafett-worker.image" . }}
    imagePullPolicy: {{ $root.Values.image.pullPolicy }}
    args: ["setup"]
    env:
      {{- include "stafett-worker.databaseUrl" $root | nindent 6 }}
    securityContext:
      {{- include "stafett-worker.containerSecurityContext" $root | nindent 6 }}
    {{- /* `helm upgrade --reuse-values` from a release older than this value
    carries no "setup" key, so the lookup must tolerate it. */}}
    {{- with ($root.Values.setup | default dict).resources }}
    resources:
      {{- toYaml . | nindent 6 }}
    {{- end }}
{{- end -}}

{{- define "stafett-worker.extraEnv" -}}
{{- range $name, $value := . }}
- name: {{ $name }}
  value: {{ $value | quote }}
{{- end }}
{{- end -}}
