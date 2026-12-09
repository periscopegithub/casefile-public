import { useParams } from "react-router";
import { EntityDetail } from "./EntityDetail";

export function EntityDetailPage() {
  const { typeId, objectId } = useParams();
  return <EntityDetail typeId={typeId ?? ""} objectId={objectId ?? ""} key={objectId} />;
}
