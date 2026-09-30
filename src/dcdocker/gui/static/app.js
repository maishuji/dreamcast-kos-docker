const buildType = document.querySelector("#build-type");
const fullImageFields = document.querySelector("#full-image-fields");
const kosPathRow = document.querySelector("#kos-path-row");

function updateFields() {
  const fullImage = buildType.value === "kos-image";
  fullImageFields.hidden = !fullImage;
  kosPathRow.hidden = fullImage;
}

buildType.addEventListener("change", updateFields);
updateFields();

