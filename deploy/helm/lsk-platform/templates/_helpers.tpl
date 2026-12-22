{{- define "lsk.image" -}}
{{- if .Values.image.digest -}}
{{ .Values.image.repository }}@{{ .Values.image.digest }}
{{- else -}}
{{ .Values.image.repository }}:{{ .Values.image.tag }}
{{- end -}}
{{- end -}}

{{- define "lsk.cloudSqlProxy" -}}
- name: cloud-sql-proxy
  restartPolicy: Always
  image: {{ .Values.cloudSql.proxyImage | quote }}
  args:
    - "--private-ip"
    - "--structured-logs"
    - "--port=5432"
    - "--health-check"
    - "--http-address=0.0.0.0"
    - "--http-port=9090"
    - {{ required "cloudSql.connectionName required" .Values.cloudSql.connectionName | quote }}
  startupProbe:
    httpGet:
      path: /startup
      port: 9090
    periodSeconds: 5
    failureThreshold: 30
  securityContext:
    runAsNonRoot: true
    runAsUser: 65532
    allowPrivilegeEscalation: false
    capabilities:
      drop: [ALL]
  resources:
    requests:
      cpu: 100m
      memory: 128Mi
    limits:
      cpu: "1"
      memory: 512Mi
{{- end -}}
