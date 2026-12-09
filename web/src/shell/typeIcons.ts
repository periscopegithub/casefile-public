import { Briefcase, Building, Car, Circle, FileText, MapPin, Phone, User, Wallet } from "lucide-react";
import type { LucideIcon } from "lucide-react";

const icons: Readonly<Record<string, LucideIcon>> = {
  User, Building, Car, Wallet, Phone, MapPin, Briefcase, FileText,
};

export function typeIcon(name: string): LucideIcon {
  return Object.hasOwn(icons, name) ? icons[name] ?? Circle : Circle;
}
