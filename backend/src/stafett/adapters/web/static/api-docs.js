// Boots the OpenAPI explorer.
//
// FastAPI's built-in Swagger page inlines this call and pulls the bundle from a
// CDN, both of which the dashboard CSP forbids (`script-src 'self'`). Keeping
// the initialisation in its own file served from our origin means the strict
// policy needs no exception.
(function initExplorer() {
  var mount = document.getElementById("swagger-ui");
  if (!mount || typeof window.SwaggerUIBundle !== "function") {
    return;
  }

  window.SwaggerUIBundle({
    url: "/openapi.json",
    dom_id: "#swagger-ui",
    // The standalone preset only adds the Swagger topbar, which would offer a
    // URL box for loading other specs. Ours is the only spec worth showing.
    presets: [window.SwaggerUIBundle.presets.apis],
    layout: "BaseLayout",
    deepLinking: true,
    showExtensions: true,
    showCommonExtensions: true,
    tryItOutEnabled: true,
    persistAuthorization: true,
  });
})();
