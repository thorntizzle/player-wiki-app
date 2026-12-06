(() => {
  const form = document.querySelector("[data-admin-invite-form]");
  if (!form) return;

  const userType = form.elements.namedItem("user_type");
  const campaign = form.elements.namedItem("campaign_slug");
  const campaignField = form.querySelector("[data-admin-invite-campaign]");
  const appScope = form.querySelector("[data-admin-invite-app-scope]");

  function updateCampaignChoice() {
    const campaignRole = userType.value === "dm" || userType.value === "player";
    campaignField.hidden = !campaignRole;
    campaign.disabled = !campaignRole;
    campaign.required = campaignRole;
    appScope.hidden = userType.value !== "admin";
  }

  userType.addEventListener("change", updateCampaignChoice);
  window.addEventListener("pageshow", updateCampaignChoice);
  updateCampaignChoice();
})();
