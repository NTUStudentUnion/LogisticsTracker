# An optional custom domain, through Cloud Run's domain mapping. Off by default.
#
# Domain mapping is a PREVIEW feature of Cloud Run with documented limits (it is available in only some
# regions, adds latency, and cannot be combined with IAP, Cloud CDN or a load balancer's other features).
# The alternative for a production site is a global external Application Load Balancer with a serverless
# NEG in front of the service, which this module does not build: README.md, "Custom domain", says how and why.
#
# What this does and does not do:
#   - With only `custom_domain` set, nothing is created: the application is merely told the domain is its
#     public address (PUBLIC_BASE_URL, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS), which is right when something
#     else (a load balancer) answers for it.
#   - With `create_domain_mapping` too, this asks Cloud Run to answer for the domain. The account that runs
#     Terraform must already be a verified owner of the domain (Search Console), or the apply fails; Cloud
#     Run then issues a certificate once the DNS records in the `dns_records` output exist, which can take
#     up to an hour. Until the certificate is ready the domain answers with a TLS error, and the
#     pipeline's smoke test (which uses the run.app address) is not affected.
resource "google_cloud_run_domain_mapping" "app" {
  count = var.create_domain_mapping ? 1 : 0

  name     = var.custom_domain
  location = var.region

  metadata {
    namespace = var.project_id
  }

  spec {
    route_name = google_cloud_run_v2_service.app.name
  }
}
