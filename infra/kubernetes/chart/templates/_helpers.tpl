{{- define "idea.selector" -}}
app.kubernetes.io/name: idea-finder
app.kubernetes.io/instance: {{ .root.Release.Name | quote }}
app.kubernetes.io/component: {{ .component | quote }}
{{- end -}}

{{- define "idea.components" -}}
app: {port: 8000, ready: /readyz, live: /healthz, uid: 10001, gid: 10001, path: /var/lib/idea-finder}
{{ if .Values.ollama.enabled -}}
ollama: {port: 11434, ready: /api/tags, live: /, uid: 10001, gid: 10001, path: /models}
{{ end -}}
{{ if .Values.monitoring.enabled -}}
prometheus: {port: 9090, ready: /-/ready, live: /-/healthy, uid: 65532, gid: 65532, path: /home/nonroot/data}
grafana: {port: 3000, ready: /api/health, live: /api/health, uid: 472, gid: 472, path: /var/lib/grafana}
{{ end -}}
{{- end -}}
