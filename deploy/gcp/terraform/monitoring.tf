# Monitoring: what would otherwise fail without anyone noticing. Off until `alert_email` is set, so a
# deployment that has not been deployed to yet (the placeholder worker image fails every scheduled run,
# and a custom domain may not have its certificate for up to a day) does not email anyone for nothing.
#
# Three things are watched, each emailed to one address:
#   1. the site: an uptime check asks /api/health (which also asks the database) from several places
#      and an alert opens when more than one of them fails for a few minutes;
#   2. the worker: an alert opens when an execution of the worker job fails (the job exits 1 when a
#      scheduled job or the delivery step raised: backend/apps/notifications/AGENTS.md);
#   3. the mail: an alert opens when the worker logs that a message "failed for good", that is after
#      six refused attempts, after which it is only sent again by a manual retry from the outbox.
#
# Not here, on purpose: a billing budget (it needs rights on the billing account, which the account that
# applies this module may not have). Every resource is free at this scale (Cloud Monitoring's free
# allowances cover a few uptime checks and alert policies). Nothing here has been applied to a real
# project: the metric and resource types were checked against Google's own metric descriptors, and the
# module is tested against mock providers, which cannot show that Google accepts the filters.

locals {
  monitoring_enabled = var.alert_email != ""

  # What the uptime check asks. The public address, unless told otherwise (variables.tf).
  uptime_check_host = coalesce(var.uptime_check_host, local.public_host)
}

resource "google_monitoring_notification_channel" "email" {
  count = local.monitoring_enabled ? 1 : 0

  display_name = "${var.name} alerts"
  type         = "email"
  labels = {
    email_address = var.alert_email
  }

  depends_on = [google_project_service.enabled]
}

# --- 1. The site ---------------------------------------------------------------------------------
# /api/health answers whatever Host it is sent and asks the database, so a pass means the service is up
# and can reach Cloud SQL. It is the probe path Cloud Run itself uses (never one ending in "z").
resource "google_monitoring_uptime_check_config" "site" {
  count = local.monitoring_enabled ? 1 : 0

  display_name = "${var.name} answers"
  period       = "300s"
  timeout      = "10s"

  http_check {
    path         = "/api/health"
    port         = 443
    use_ssl      = true
    validate_ssl = true

    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = local.uptime_check_host
    }
  }

  depends_on = [google_project_service.enabled]
}

# Google's own pattern for an uptime alert: count the checking locations that failed in the last
# window and open an incident when more than one did, so a single location's network trouble is not an
# alert. The service scales to zero, so a check that arrives to a cold instance is slow (a few seconds,
# inside the 10-second timeout) and the same moment's checks from other places wait behind it.
resource "google_monitoring_alert_policy" "site_down" {
  count = local.monitoring_enabled ? 1 : 0

  display_name = "${var.name}: the site is not answering"
  combiner     = "OR"

  conditions {
    display_name = "The uptime check fails from more than one place"

    condition_threshold {
      filter          = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND metric.label.check_id=\"${google_monitoring_uptime_check_config.site[0].uptime_check_id}\" AND resource.type=\"uptime_url\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = 1

      aggregations {
        alignment_period     = "1200s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["resource.*"]
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.email[0].id]

  documentation {
    mime_type = "text/markdown"
    content   = "https://${local.uptime_check_host}/api/health did not answer from several places. Look at the service's logs (`gcloud run services logs read ${var.name} --region ${var.region}`), then at whether the database is up. If the custom domain's certificate is still being issued, point `uptime_check_host` at the run.app host for now."
  }

  depends_on = [google_project_service.enabled]
}

# --- 2. The worker --------------------------------------------------------------------------------
# `completed_execution_count` is a delta metric with one series per result (succeeded, failed,
# cancelled), so the failed series only has points when something failed. An incident therefore closes
# by itself after `auto_close` (the minimum is 30 minutes) once failures stop.
resource "google_monitoring_alert_policy" "worker_failed" {
  count = local.monitoring_enabled ? 1 : 0

  display_name = "${var.name}: a worker run failed"
  combiner     = "OR"

  conditions {
    display_name = "An execution of the worker job failed"

    condition_threshold {
      filter          = "metric.type=\"run.googleapis.com/job/completed_execution_count\" AND resource.type=\"cloud_run_job\" AND resource.label.job_name=\"${local.worker_job_name}\" AND metric.label.result=\"failed\""
      duration        = "0s"
      comparison      = "COMPARISON_GT"
      threshold_value = 0

      aggregations {
        alignment_period   = "900s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  alert_strategy {
    auto_close = "1800s"
  }

  notification_channels = [google_monitoring_notification_channel.email[0].id]

  documentation {
    mime_type = "text/markdown"
    content   = "A run of the worker job (`${local.worker_job_name}`) exited with an error: a scheduled job or the email delivery step raised. Reminders and email may be late. See what failed: `gcloud run jobs executions list --job ${local.worker_job_name} --region ${var.region}`, then `gcloud run jobs executions describe EXECUTION --region ${var.region}` and the job's logs."
  }

  depends_on = [google_project_service.enabled]
}

# --- 3. The mail ----------------------------------------------------------------------------------
# apps/notifications/service.py logs "Email N failed for good after 6 attempts: ..." once, at ERROR, when
# a message has used up its attempts. Django logs plain text to the console, so Cloud Run keeps it as
# `textPayload`. At most one email an hour from this policy, however many messages fail.
resource "google_monitoring_alert_policy" "mail_failed" {
  count = local.monitoring_enabled ? 1 : 0

  display_name = "${var.name}: an email failed for good"
  combiner     = "OR"

  conditions {
    display_name = "The worker logged that an email failed for good"

    condition_matched_log {
      filter = "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"${local.worker_job_name}\" AND textPayload:\"failed for good after\""
    }
  }

  alert_strategy {
    notification_rate_limit {
      period = "3600s"
    }
    auto_close = "1800s"
  }

  notification_channels = [google_monitoring_notification_channel.email[0].id]

  documentation {
    mime_type = "text/markdown"
    content   = "An email was refused six times and is now marked failed. It is not sent again by itself. Find out why (the log line names the error: a wrong SMTP password, an address the mail service refuses, a sender that is not verified), fix it, then press Retry on the message in the application's Email outbox page (it needs the settings permission)."
  }

  depends_on = [google_project_service.enabled]
}
