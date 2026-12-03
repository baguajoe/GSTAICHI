import { useEffect } from "react";
import { useLocation } from "react-router-dom";

// Where a visitor came from: the ?ref= on the link they arrived with (for example ?ref=youtube on the links
// under Vincent's YouTube clips). Kept in this browser until they sign up or subscribe, then saved on their
// account by the server. The first ref wins, so a later link does not replace it.

const REF_KEY = "tcc_ref";

const clean = (value) => (value || "").trim().toLowerCase().replace(/[^a-z0-9_.-]+/g, "-").replace(/^[-.]+|[-.]+$/g, "").slice(0, 40);

export const getRef = () => {
    try {
        return localStorage.getItem(REF_KEY) || undefined;
    } catch (e) {
        return undefined;
    }
};

export const useRememberRef = () => {
    const { search } = useLocation();
    useEffect(() => {
        const ref = clean(new URLSearchParams(search).get("ref"));
        if (!ref) return;
        try {
            if (!localStorage.getItem(REF_KEY)) localStorage.setItem(REF_KEY, ref);
        } catch (e) {
            // Storage blocked (private browsing): the ref is just not counted
        }
    }, [search]);
};
