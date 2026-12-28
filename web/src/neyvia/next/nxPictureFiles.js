// Save a copy preserves the source bytes. Suggest a matching extension on the
// computer running Studio, including when a phone has no project open.
export function pictureCopyPath(asset, cwd = "") {
  const project = String(cwd || "").replaceAll("\\", "/").replace(/\/+$/, "");
  const folder = project ? project + "/images" : "~/Pictures";
  const suffix = ({ JPEG: "jpg", MPO: "jpg", TIFF: "tif" })[asset.format] || asset.format?.toLowerCase() || "png";
  return `${folder}/image-${asset.sha256.slice(0, 8)}.${suffix}`;
}

export function pictureProblem(message) {
  if (/already there, and a copy never replaces/.test(message)) return "A file with that name already exists. Choose a different name.";
  if (/^The copy could not be saved in /.test(message)) return "The copy could not be saved there. Check the folder and free space, or try another location.";
  if (/^Give the whole place/.test(message)) return "Enter the full path, including the folder and filename.";
  if (/^(That picture|The picture|Choose a picture|This picture|The image couldn't be read)/.test(message)) return message;
  return "";
}
