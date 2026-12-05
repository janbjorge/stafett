{{- define "stafett.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "stafett.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "stafett.databaseSecret" -}}
{{- required "database.existingSecret is required: create a Secret with key DATABASE_URL and pass --set database.existingSecret=<name>" .Values.database.existingSecret -}}
{{- end -}}

{{/* The one image; the container's args pick the role. */}}
{{- define "stafett.image" -}}
{{- if .root.Values.image.digest -}}
{{ .root.Values.image.repository }}@{{ .root.Values.image.digest }}
{{- else -}}
{{ .root.Values.image.repository }}:{{ .root.Values.image.tag | default .root.Chart.AppVersion }}
{{- end -}}
{{- end -}}

{{/* Selector labels; call with (dict "root" $ "component" "enqueue"). */}}
{{- define "stafett.selectorLabels" -}}
app.kubernetes.io/name: {{ include "stafett.name" .root }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "stafett.labels" -}}
{{ include "stafett.selectorLabels" . }}
app.kubernetes.io/version: {{ .root.Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .root.Chart.Name .root.Chart.Version }}
{{- end -}}

{{- define "stafett.containerSecurityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
{{- end -}}

{{- define "stafett.dbEnv" -}}
- name: DATABASE_URL
  valueFrom:
    secretKeyRef:
      name: {{ include "stafett.databaseSecret" . }}
      key: {{ .Values.database.key }}
{{- end -}}

{{/*
The pod spec both roles share, up to the role's own container. Call with
(dict "root" $ "role" "enqueue"). Every pod runs pgqueuer's upgrade into
schema "stafett" (ADR 0004) as an init container, so no pod starts on a schema
older than its image. It is idempotent, and pgqueuer's schema lock serialises
concurrent runs.
*/}}
{{- define "stafett.podSpec" -}}
{{- $root := .root -}}
automountServiceAccountToken: false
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
{{- with $root.Values.affinity }}
affinity:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- with $root.Values.topologySpreadConstraints }}
topologySpreadConstraints:
  {{- range . }}
  {{- $c := deepCopy . }}
  {{- if not $c.labelSelector }}
  {{- $_ := set $c "labelSelector" (dict "matchLabels" (include "stafett.selectorLabels" (dict "root" $root "component" $.role) | fromYaml)) }}
  {{- end }}
  - {{ toYaml $c | nindent 4 | trim }}
  {{- end }}
{{- end }}
{{- with $root.Values.priorityClassName }}
priorityClassName: {{ . }}
{{- end }}
initContainers:
  - name: setup
    image: {{ include "stafett.image" (dict "root" $root) }}
    imagePullPolicy: {{ $root.Values.image.pullPolicy }}
    args: ["setup"]
    env:
      {{- include "stafett.dbEnv" $root | nindent 6 }}
    securityContext:
      {{- include "stafett.containerSecurityContext" $root | nindent 6 }}
    {{- /* `helm upgrade --reuse-values` from a release older than this value
    carries no "setup" key, so the lookup must tolerate it. */}}
    {{- with ($root.Values.setup | default dict).resources }}
    resources:
      {{- toYaml . | nindent 6 }}
    {{- end }}
{{- end -}}

{{- define "stafett.extraEnv" -}}
{{- range $name, $value := . }}
- name: {{ $name }}
  value: {{ $value | quote }}
{{- end }}
{{- end -}}
