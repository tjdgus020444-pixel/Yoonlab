import React from 'react';

interface WelcomePageProps {
  onEnterSite: () => void;
  onEnterRegional: () => void;
  onEnterDiagrams: () => void;
}

export const WelcomePage: React.FC<WelcomePageProps> = ({
  onEnterSite,
  onEnterRegional,
  onEnterDiagrams,
}) => {
  return (
    <div className="welcome-page">
      <div className="welcome-center">
        <div className="welcome-title-block">
          <h1 className="welcome-title">윤성현 실험실</h1>
          <p className="welcome-credit">made by 윤성현</p>
        </div>

        <div className="welcome-btn-row">
          <button
            type="button"
            className="welcome-site-btn"
            onClick={onEnterSite}
          >
            SITE
          </button>
          <button
            type="button"
            className="welcome-site-btn"
            onClick={onEnterRegional}
          >
            광역지도
          </button>
          <button
            type="button"
            className="welcome-site-btn"
            onClick={onEnterDiagrams}
          >
            QGIS 다이어그램
          </button>
        </div>
      </div>
    </div>
  );
};
